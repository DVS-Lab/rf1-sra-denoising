# Respect an explicit interpreter, the project environment or the lab configuration.
PYTHON ?= $(shell bash -c 'source code/project_config.sh; echo "$$DEN_PYTHON"')
.PHONY: test shell privacy
test: shell
	"$(PYTHON)" -m pytest -q
shell:
	@for f in code/*.sh; do bash -n "$$f" || exit 1; done
privacy:
	"$(PYTHON)" code/records.py check
