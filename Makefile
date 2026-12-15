.PHONY: install test lint eval eval-hindsight serve data
install: ; pip install -e ".[dev]"
test: ; pytest -q
lint: ; ruff check src tests && ruff format --check src tests
data: ; clearledger generate
eval: ; clearledger eval --memory local
eval-hindsight: ; clearledger eval --memory hindsight
serve: ; clearledger serve
