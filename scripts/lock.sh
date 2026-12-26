#!/bin/sh
# Write requirements.lock from pyproject.toml. Runs in the website's Python: see `make lock`.
set -e
pip install -q --root-user-action=ignore --disable-pip-version-check pip-tools
python -c 'import tomllib; print(*tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"], sep="\n")' > /tmp/direct.in
CUSTOM_COMPILE_COMMAND="make lock" pip-compile -q --generate-hashes --strip-extras --allow-unsafe \
  --no-annotate --output-file requirements.lock "$@" /tmp/direct.in
