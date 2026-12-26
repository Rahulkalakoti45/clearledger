.PHONY: install test lint eval eval-hindsight redteam serve data lock audit
install: ; pip install -e ".[dev]"
test: ; pytest -q
lint: ; ruff check . && ruff format --check . && mypy
data: ; clearledger generate
eval: ; clearledger eval --memory local
eval-hindsight: ; clearledger eval --memory hindsight
serve: ; clearledger serve
redteam: ; clearledger redteam
# Known vulnerabilities in the exact versions the website runs. Why one is ignored: SECURITY.md
audit: ; pip-audit -r requirements.lock --disable-pip --ignore-vuln CVE-2026-137940
# Refresh the exact versions and fingerprints used by the Docker image (needs Docker).
lock: ; docker run --rm -v "$(CURDIR):/repo" -w /repo python:3.12-slim sh scripts/lock.sh --upgrade
