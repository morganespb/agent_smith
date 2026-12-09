import json
import re
import signal
import time
from llm.client import LLMClient, LLMError
from models import AgentLimits, MBPPTaskInput, SolutionOutput, StepMetrics
from sandbox import Sandbox

MAX_FEEDBACK_CHARS = 1000
TIME_MARGIN_SECONDS = 20
CHARS_PER_TOKEN = 3  # cautious: real tokenizers average about 4 characters per token
NO_CODE_FEEDBACK = (
    "No valid code block was found in the model's response. "
    "Reply with a ```python block ending with <end_code>."
)

FENCE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)(```|$)", re.S)
INVOKE = re.compile(r'<invoke name="(\w+)">(.*?)</invoke>', re.S)
PARAM = re.compile(r'<parameter name="(\w+)">(.*?)</parameter>', re.S)
TOOL_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
REACT = re.compile(r"Action:\s*(\w+)\s*\nAction Input:\s*(\{.*\})", re.S)

SYSTEM_INSTRUCTIONS = """You solve tasks by writing Python code. Never look up
a solution online. Do not copy or download a solution. Don't do any network request.
Reply with a short thought, then ONE code block:
```python
# your code
```
<end_code>
Your code is executed in a sandbox and you receive what it printed as feedback.
Use print() to see values. When you have the answer, call final_answer(answer)
where answer is a string containing the solution code.
Example:
```python
solution = '''
def add(a, b):
    return a + b
'''
print(run_tests(code=solution, test_list=["assert add(1, 2) == 3"]))
```
<end_code>
Then, once the tests pass:
```python
final_answer(solution)
```
<end_code>
"""


def build_task_prompt(task: MBPPTaskInput) -> str:
    parts = [
        f"Task definition: {task.task_definition}",
        f"Function definition: {task.function_definition}",
        "Imports needed by the tests: ",
        *task.test_imports,
        "Tests that must pass: ",
        *task.test_list,
        "Run these tests in your code before calling final_answer.",
    ]
    return "\n".join(parts)


def stop_on_sigterm() -> None:
    """SIGTERM (sent by the moulinette at the time limit) raises SystemExit like Ctrl-C
    raises KeyboardInterrupt: the loop stops, `finally` blocks clean up, solution.json
    is still written."""

    def handler(signum: int, frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, handler)


def as_call(name: str, args: dict) -> str:
    # read_file, {"filepath": "x"} -> result = read_file(filepath='x')
    inner = ", ".join(f"{k}={v!r}" for k, v in args.items())
    return f"result = {name}({inner})\nprint(result)"


def tool_calls(text: str) -> tuple[list[str], list[str]]:
    """Non-Python tool calls converted to Python: returns (calls, formats found)."""
    calls, formats = [], []
    for name, body in INVOKE.findall(text):
        calls.append(as_call(name, dict(PARAM.findall(body))))
        formats.append("XML <invoke>")
    for raw in TOOL_CALL.findall(text):
        try:
            data = json.loads(raw)
            calls.append(as_call(data["name"], data.get("arguments", {})))
            formats.append("JSON <tool_call>")
        except (ValueError, KeyError, TypeError):
            pass
    for name, raw in REACT.findall(text):
        try:
            calls.append(as_call(name, json.loads(raw)))
            formats.append("ReAct Action")
        except (ValueError, AttributeError):
            pass
    return calls, formats


def extract_code(text: str) -> tuple[str | None, str]:
    text = text.split("<end_code>")[0]
    found = FENCE.findall(text)
    blocks = [body for body, _ in found if body.strip()]
    if blocks:
        feedback = ""
        if found[-1][1] == "":
            feedback += "The code block was malformed (closing ``` missing) but was run anyway.\n"
        if len(blocks) > 1:
            feedback += f"{len(blocks)} code blocks were found and run in order.\n"
        return "\n\n".join(blocks), feedback
    calls, formats = tool_calls(text)
    if calls:
        feedback = (
            f"No ```python block was found, but {len(calls)} tool call(s) in "
            f"{', '.join(sorted(set(formats)))} format were converted to Python and run:\n"
            + "\n".join(calls) + "\nNext time, reply with a ```python block.\n"
        )
        return "\n".join(calls), feedback
    return None, ""


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    return text[:half] + "\nTool output was truncated due to size limits\n" + text[-half:]


def execute(
    sandbox: Sandbox, llm_output: str, max_chars: int, time_left: float
) -> tuple[str, str, str | None]:
    """Runs the code of one LLM reply: returns (code, feedback, final answer or None)."""
    code, feedback = extract_code(llm_output)
    if code is None:
        return "", NO_CODE_FEEDBACK, None
    result = sandbox.execute(code, time_limit=time_left)
    if result.final_answer is not None:
        return code, feedback + result.output + "\n[final_answer() called]", result.final_answer
    output = result.output or "(no output, use print() to see values)"
    return code, truncate(feedback + output, max_chars), None


def estimate_next_input(messages: list[dict], steps: list[StepMetrics]) -> int:
    """Input tokens of the next call: the whole conversation is sent again each time."""
    if not steps:
        return sum(len(m["content"]) for m in messages) // CHARS_PER_TOKEN
    new = messages[-2:]  # the last reply and its feedback, added since the last call
    return steps[-1].input_tokens + sum(len(m["content"]) for m in new) // CHARS_PER_TOKEN


def budget_exhausted(
    steps: list[StepMetrics], limits: AgentLimits, deadline: float, next_input: int
) -> str | None:
    if time.perf_counter() >= deadline:
        return "time budget exhausted"
    if sum(s.input_tokens for s in steps) + next_input > limits.max_input_tokens:
        return "input token budget exhausted (the next call would go over the limit)"
    if sum(s.output_tokens for s in steps) >= limits.max_output_tokens:
        return "output token budget exhausted"
    return None


def run_agent(
    llm: LLMClient,
    sandbox: Sandbox,
    system_prompt: str,
    task: str,
    limits: AgentLimits,
    task_id: str,
    benchmark: str = "mbpp",
    max_feedback_chars: int = MAX_FEEDBACK_CHARS,
    start: float | None = None,
) -> SolutionOutput:
    """The Thought -> Code -> Observation loop.
    start: time.perf_counter() when the program started (setup time counts in the limit)."""
    start = time.perf_counter() if start is None else start
    deadline = start + limits.timeout_seconds - TIME_MARGIN_SECONDS
    system_prompt = system_prompt + "\n" + sandbox.manual()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task},
    ]
    steps: list[StepMetrics] = []
    solution, error = None, "max_iterations reached"
    failed_requests = 0

    for i in range(1, limits.max_iterations + 1):
        problem = budget_exhausted(steps, limits, deadline, estimate_next_input(messages, steps))
        if problem:
            error = problem
            break
        output_left = limits.max_output_tokens - sum(s.output_tokens for s in steps)
        try:
            reply = llm.complete(
                messages,
                max_tokens=min(llm.model.max_tokens_per_call, output_left),
                timeout=deadline - time.perf_counter(),
            )
        except LLMError as e:
            error, failed_requests = str(e), e.attempts
            break
        except (SystemExit, KeyboardInterrupt) as e:  # SIGTERM / Ctrl-C during the call
            error = f"agent stopped by {type(e).__name__}"
            break
        stopped = False
        try:
            code, feedback, answer = execute(
                sandbox, reply.text, max_feedback_chars, deadline - time.perf_counter()
            )
        except (SystemExit, KeyboardInterrupt) as e:  # raised by the code or by a signal
            code = extract_code(reply.text)[0] or ""
            feedback, answer = f"[stopped: {type(e).__name__}]", None
            error, stopped = f"agent stopped by {type(e).__name__}", True
        steps.append(
            StepMetrics(
                step=i,
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
                request_time_ms=reply.request_time_ms,
                api_url=llm.provider.base_url,
                model_name=reply.model_name,
                llm_output=reply.text,
                sandbox_input=code,
                sandbox_output=feedback,
                retries=reply.retries,
            )
        )
        if answer is not None:
            solution, error = answer, None
            break
        if stopped:
            break
        messages.append({"role": "assistant", "content": reply.text})
        messages.append({"role": "user", "content": f"Observation:\n{feedback}"})

    return SolutionOutput.from_steps(
        steps,
        failed_requests,
        task_id=task_id,
        benchmark=benchmark,
        success=solution is not None,
        solution=solution or "",
        total_time_seconds=time.perf_counter() - start,
        system_prompt=system_prompt,
        error=error,
    )
