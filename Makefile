PYTHON ?= python3
.PHONY: test shell privacy
test: shell
	$(PYTHON) -m pytest -q
shell:
	@for f in code/*.sh; do bash -n "$$f" || exit 1; done
privacy:
	$(PYTHON) code/records.py check
