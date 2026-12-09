from agent_mbpp.loop import NO_CODE_FEEDBACK, extract_code


def test_no_code_block():
    assert extract_code("I think the answer is 42.") == (None, "")
    assert NO_CODE_FEEDBACK.startswith("No valid code block")


def test_python_blocks():
    assert extract_code("```python\nprint(1)\n```\n<end_code>") == ("print(1)\n", "")
    code, feedback = extract_code("```python\nprint(1)\n")
    assert code.strip() == "print(1)" and "malformed" in feedback
    code, feedback = extract_code("```python\na = 1\n```\n```python\nprint(a)\n```")
    assert "a = 1" in code and "print(a)" in code and "2 code blocks" in feedback


def test_other_formats_are_converted_with_feedback():
    expected = "result = read_file(filepath='/a')\nprint(result)"
    replies = {
        "XML <invoke>": '<invoke name="read_file"><parameter name="filepath">/a</parameter>'
        "</invoke>",
        "JSON <tool_call>": '<tool_call>{"name": "read_file", "arguments": {"filepath": "/a"}}'
        "</tool_call>",
        "ReAct Action": 'Action: read_file\nAction Input: {"filepath": "/a"}',
    }
    for fmt, reply in replies.items():
        code, feedback = extract_code(reply)
        assert code == expected and fmt in feedback and "converted" in feedback
