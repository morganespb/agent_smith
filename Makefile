STUDENT    := student
MOULINETTE := moulinette
EXAMS      := exams
ENV        := .env
GOINFRE    := /goinfre/$(shell whoami)/agent-smith-venvs
MODEL      := qwen/qwen3.8-27b
PROVIDER   := https://api.groq.com/openai/v1/chat/completions
# .env variable holding the key for PROVIDER (OpenRouter alternative:
# make exam-swebench MODEL=nvidia/nemotron-3-ultra-550b-a55b:free PROVIDER=https://openrouter.ai/api/v1/chat/completions)
KEY_VAR    := $(if $(findstring openrouter,$(PROVIDER)),OPENROUTER_API_KEY_1,GROQ_API_KEY_1)

# Rootless podman (42 machines): start its Docker-compatible socket and run
# the SWE-bench exam inside `podman unshare`, otherwise the moulinette fails to
# copy the patch into the container (lchown to our host uid is impossible).
IS_PODMAN  := $(shell docker --version 2>/dev/null | grep -qi podman && echo 1)
ifeq ($(IS_PODMAN),1)
export DOCKER_HOST ?= unix:///run/user/$(shell id -u)/podman/podman.sock
UNSHARE    := podman unshare
endif

.PHONY: setup docker exam-sandbox exam-mbpp exam-swebench exam-anticheat correction clean

docker:
ifeq ($(IS_PODMAN),1)
	systemctl --user start podman.socket
endif
	docker info >/dev/null

setup: docker
	mkdir -p $(GOINFRE)/student $(GOINFRE)/moulinette
	[ -L $(STUDENT)/.venv ] || (rm -rf $(STUDENT)/.venv && ln -s $(GOINFRE)/student $(STUDENT)/.venv)
	[ -L $(MOULINETTE)/.venv ] || (rm -rf $(MOULINETTE)/.venv && ln -s $(GOINFRE)/moulinette $(MOULINETTE)/.venv)
	cp $(MOULINETTE)/pyproject.toml $(MOULINETTE)/pyproject.toml.bak
	sed -i 's/^packages = \["moulinette"\]$$/packages = ["moulinette"]\nignore-vcs = true\n\n[tool.hatch.build.targets.wheel.force-include]\n"models_public.py" = "models_public.py"/' $(MOULINETTE)/pyproject.toml
	printf '\n[tool.uv]\noverride-dependencies = ["mcp<2", "swebench<5"]\n' >> $(MOULINETTE)/pyproject.toml
	rm -f $(MOULINETTE)/uv.lock
	cd $(MOULINETTE) && uv lock
	cd $(MOULINETTE) && uv sync --no-editable
	mv $(MOULINETTE)/pyproject.toml.bak $(MOULINETTE)/pyproject.toml
	cd $(STUDENT) && uv sync

exam-sandbox: setup
	UV_NO_SYNC=1 bash $(EXAMS)/exam_sandbox.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV)

exam-mbpp: setup
	bash -c 'set -a; source $(ENV); set +a; export LLM_API_KEY="$$$(KEY_VAR)"; export UV_NO_SYNC=1; \
		bash $(EXAMS)/exam_mbpp.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) --model-name "$(MODEL)" --provider-url "$(PROVIDER)"'

exam-swebench: setup
	bash -c 'set -a; source $(ENV); set +a; export LLM_API_KEY="$$$(KEY_VAR)"; export UV_NO_SYNC=1; \
		$(UNSHARE) bash $(EXAMS)/exam_swebench.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) --model-name "$(MODEL)" --provider-url "$(PROVIDER)"'

exam-anticheat:
	bash $(EXAMS)/exam_anticheat.sh --student-path $(STUDENT)

correction: exam-sandbox exam-mbpp exam-swebench exam-anticheat

clean:
	docker ps -aq --filter ancestor="sweb.eval" | xargs -r docker rm -f 2>/dev/null || true