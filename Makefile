.PHONY: install test lint eval eval-hindsight redteam serve data lock
install: ; pip install -e ".[dev]"
test: ; pytest -q
lint: ; ruff check . && ruff format --check .
data: ; clearledger generate
eval: ; clearledger eval --memory local
eval-hindsight: ; clearledger eval --memory hindsight
serve: ; clearledger serve
redteam: ; clearledger redteam
# Refresh the exact versions used by the Docker image (needs Docker).
lock:
	@{ sed -n '/^#/p' requirements.lock; docker run --rm -v "$(CURDIR)/pyproject.toml:/p.toml:ro" python:3.12-slim sh -c \
	'python -c "import tomllib; print(*tomllib.load(open(\"/p.toml\",\"rb\"))[\"project\"][\"dependencies\"], sep=\"\\n\")" > /r && pip install -q --root-user-action=ignore --disable-pip-version-check -r /r && pip freeze'; } > requirements.lock.new && mv requirements.lock.new requirements.lock
