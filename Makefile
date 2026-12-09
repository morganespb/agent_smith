# Runs the official exam scripts (exams/). Run `make` (or `make help`) to see the commands.

# this repository is the student folder
STUDENT    := .
MOULINETTE := moulinette
EXAMS      := exams
ENV        := .env
GOINFRE    := /goinfre/$(shell whoami)/agent-smith-venvs

# Provider shortcuts: P picks the URL, the default model and the .env key.
# Override any of them: make mbpp P=openrouter M=inclusionai/ling-3.2-flash:free
P          := gemini
URL_groq         := https://api.groq.com/openai/v1/chat/completions
URL_openrouter   := https://openrouter.ai/api/v1/chat/completions
URL_gemini       := https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
MODEL_groq       := qwen/qwen3.8-27b
MODEL_openrouter := nvidia/nemotron-3-ultra-550b-a55b:free
MODEL_gemini     := gemini-flash-lite-latest
KEY_groq         := GROQ_API_KEY
KEY_openrouter   := OPENROUTER_API_KEY
KEY_gemini       := GEMINI_API_KEY
PROVIDER   := $(URL_$(P))
M          := $(MODEL_$(P))
MODEL      := $(M)
KEY        := $(KEY_$(P))
# LLM_API_KEY = the first of <KEY>_1, <KEY>, <KEY>S found in .env (the agent also reads
# these names itself for the providers of models.json; LLM_API_KEY is for the others)
EXPORT_KEY := export LLM_API_KEY="$${$(KEY)_1:-$${$(KEY):-$${$(KEY)S:-}}}"

# Rootless podman (42 machines): start its Docker-compatible socket and run
# the SWE-bench exam inside `podman unshare`, otherwise the moulinette fails to
# copy the patch into the container (lchown to our host uid is impossible).
IS_PODMAN  := $(shell docker --version 2>/dev/null | grep -qi podman && echo 1)
ifeq ($(IS_PODMAN),1)
export DOCKER_HOST ?= unix:///run/user/$(shell id -u)/podman/podman.sock
UNSHARE    := podman unshare
endif

ESC = $(shell printf '\033')
BOLD = $(ESC)[1m
PURPLE = $(ESC)[35m
GREEN = $(ESC)[32m
RED = $(ESC)[31m
GREY = $(ESC)[90m
CYAN = $(ESC)[36m
RESET = $(ESC)[0m

STEP = $(BOLD)$(PURPLE)➜
OK = $(BOLD)$(GREEN)✔
KO = $(BOLD)$(RED)✘

# exam_sandbox.sh makes a throwaway git commit in its testbed and stops silently (set -e)
# when git has no user name/email: give that commit one
GIT_ID     := GIT_AUTHOR_NAME=exam GIT_AUTHOR_EMAIL=exam@localhost \
	GIT_COMMITTER_NAME=exam GIT_COMMITTER_EMAIL=exam@localhost

.DEFAULT_GOAL := help
.PHONY: help logo setup docker check exam-sandbox exam-mbpp exam-swebench exam-anticheat \
	correction clean sandbox mbpp swe swebench anticheat all

help: logo
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "help" "show this help"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "sandbox" "sandbox security + MCP tests (= exam-sandbox)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "mbpp" "5 random MBPP tasks, pass = 4/5 (= exam-mbpp)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "swe" "3 random SWE-bench tasks, pass = 2/3 (= exam-swebench, swebench)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "anticheat" "grep checks for solution lookups, on our code (= exam-anticheat)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "all" "the four above, in that order (= correction)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "setup" "install the student + moulinette venvs (run by the exams)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "clean" "remove leftover SWE-bench containers (ours + sweb.eval)"
	@printf "\n$(BOLD)Settings$(RESET) $(GREY)(change with P=groq|openrouter|gemini M=<model>)$(RESET)\n"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "P" "$(P)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "M" "$(MODEL)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "URL" "$(PROVIDER)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "key" "$(KEY)_1, $(KEY) or $(KEY)S in $(ENV)"
	@printf "\n$(BOLD)Examples$(RESET)\n"
	@printf "  $(GREY)make mbpp$(RESET)\n"
	@printf "  $(GREY)make mbpp P=openrouter$(RESET)\n"
	@printf "  $(GREY)make swe P=openrouter M=inclusionai/ling-3.2-flash:free$(RESET)\n"

logo:
	@printf "$(BOLD)$(PURPLE)%s\n" '  ____  __  __ ___ _____ _   _ '
	@printf "%s\n" ' / ___||  \/  |_ _|_   _| | | |'
	@printf "%s\n" ' \___ \| |\/| || |  | | | |_| |'
	@printf "%s\n" '  ___) | |  | || |  | | |  _  |'
	@printf "%s$(RESET)\n" ' |____/|_|  |_|___| |_| |_| |_|'
	@printf "$(GREY)   Agent Smith$(RESET)\n\n"

# short aliases
sandbox: exam-sandbox
mbpp: exam-mbpp
swe swebench: exam-swebench
anticheat: exam-anticheat
all: correction

check:
	@[ -n "$(PROVIDER)" ] || (echo "$(KO) unknown provider P=$(P): use groq, openrouter or gemini$(RESET)"; exit 1)
	@[ -f "$(ENV)" ] || (echo "$(KO) $(ENV) not found: create it next to this Makefile$(RESET)"; exit 1)

docker:
	@echo "$(STEP) Checking docker$(RESET)"
ifeq ($(IS_PODMAN),1)
	@systemctl --user start podman.socket
endif
	@docker info >/dev/null && echo "$(OK) Docker ready !$(RESET)" || (echo "$(KO) Docker is not running$(RESET)"; exit 1)

setup: docker
	@echo "$(STEP) Installing student + moulinette venvs$(RESET) $(GREY)($(GOINFRE))$(RESET)"
	@mkdir -p $(GOINFRE)/student $(GOINFRE)/moulinette
	@[ -L $(STUDENT)/.venv ] || (rm -rf $(STUDENT)/.venv && ln -s $(GOINFRE)/student $(STUDENT)/.venv)
	@[ -L $(MOULINETTE)/.venv ] || (rm -rf $(MOULINETTE)/.venv && ln -s $(GOINFRE)/moulinette $(MOULINETTE)/.venv)
	@cp $(MOULINETTE)/pyproject.toml $(MOULINETTE)/pyproject.toml.bak
	@cp $(MOULINETTE)/uv.lock $(MOULINETTE)/uv.lock.bak
	@sed -i 's/^packages = \["moulinette"\]$$/packages = ["moulinette"]\nignore-vcs = true\n\n[tool.hatch.build.targets.wheel.force-include]\n"models_public.py" = "models_public.py"/' $(MOULINETTE)/pyproject.toml
	@printf '\n[tool.uv]\noverride-dependencies = ["mcp<2", "swebench<5"]\n' >> $(MOULINETTE)/pyproject.toml
	@rm -f $(MOULINETTE)/uv.lock
	@cd $(MOULINETTE) && uv lock --python 3.12
	@cd $(MOULINETTE) && uv sync --no-editable --python 3.12
	@mv $(MOULINETTE)/pyproject.toml.bak $(MOULINETTE)/pyproject.toml
	@mv $(MOULINETTE)/uv.lock.bak $(MOULINETTE)/uv.lock
	@cd $(STUDENT) && uv sync && echo "$(OK) Setup done !$(RESET)" || (echo "$(KO) Setup failed$(RESET)"; exit 1)

exam-sandbox: check setup
	@echo "$(STEP) Sandbox exam ...$(RESET)"
	@UV_NO_SYNC=1 $(GIT_ID) bash $(EXAMS)/exam_sandbox.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) \
		&& echo "$(OK) Sandbox exam passed !$(RESET)" || (echo "$(KO) Sandbox exam failed$(RESET)"; exit 1)

exam-mbpp: check setup
	@echo "$(STEP) MBPP exam with $(MODEL) ...$(RESET) $(GREY)($(PROVIDER))$(RESET)"
	@bash -c 'set -a; source $(ENV); set +a; $(EXPORT_KEY); export UV_NO_SYNC=1; \
		bash $(EXAMS)/exam_mbpp.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) --model-name "$(MODEL)" --provider-url "$(PROVIDER)"' \
		&& echo "$(OK) MBPP exam passed !$(RESET)" || (echo "$(KO) MBPP exam failed$(RESET)"; exit 1)

exam-swebench: check setup
	@echo "$(STEP) SWE-bench exam with $(MODEL) ...$(RESET) $(GREY)($(PROVIDER))$(RESET)"
	@bash -c 'set -a; source $(ENV); set +a; $(EXPORT_KEY); export UV_NO_SYNC=1; \
		$(UNSHARE) bash $(EXAMS)/exam_swebench.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) --model-name "$(MODEL)" --provider-url "$(PROVIDER)"' \
		&& echo "$(OK) SWE-bench exam passed !$(RESET)" || (echo "$(KO) SWE-bench exam failed$(RESET)"; exit 1)

exam-anticheat:
	@echo "$(STEP) Anti-cheat checks ...$(RESET) $(GREY)(our code: $(MOULINETTE)/ and $(EXAMS)/ are excluded)$(RESET)"
	@tmp=$$(mktemp -d) && mkdir $$tmp/student \
		&& tar -C $(STUDENT) --exclude=./$(MOULINETTE) --exclude=./$(EXAMS) --exclude=./.venv \
			--exclude=./.git -cf - . | tar -C $$tmp/student -xf - \
		&& bash $(EXAMS)/exam_anticheat.sh --student-path $$tmp/student; status=$$?; rm -rf $$tmp; \
		[ $$status -eq 0 ] && echo "$(OK) Anti-cheat passed !$(RESET)" || (echo "$(KO) Anti-cheat needs review$(RESET)"; exit 1)

correction: exam-sandbox exam-mbpp exam-swebench exam-anticheat

clean:
	@docker ps -aq --filter name=agent-smith- | xargs -r docker rm -f >/dev/null 2>&1 || true
	@docker ps -a --format '{{.ID}} {{.Image}}' | grep sweb.eval | cut -d' ' -f1 \
		| xargs -r docker rm -f >/dev/null 2>&1 || true
	@echo "$(OK) Cleaned !$(RESET)"
