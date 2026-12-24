# The commands the checks call. Only the steward and the deputy change this
# file, in an upkeep pull request.
#
#   make build    build the program from a clean checkout
#   make cases    run every case and print the results
#   make smoke    run only the smoke cases
#   make lint     run the formatter and the linter
#   make check    run the five checks as GitHub will, for the issue you name:
#                 make check ISSUE=12

.PHONY: build cases smoke lint check

build:
	python3 -c "import ast, sys; ast.parse(open('bin/hello', encoding='utf-8').read(), 'bin/hello')"

cases: build
	python3 harness/run.py

smoke: build
	python3 harness/run.py --only smoke/

lint:
	python3 tools/format_check.py

check:
	python3 tools/checks.py all $(if $(ISSUE),--issue $(ISSUE)) $(if $(UPKEEP),--upkeep) $(if $(REVERTS),--reverts $(REVERTS))
