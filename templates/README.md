# Activation templates

The four L1 templates retain the canonical task parameterizations and all 60
contrast rows. See [source commits and changes](../docs/source-model-audit.md)
and [ordered vectors and scaling](../docs/contrast-crosswalk.tsv). The
[original MIT notice](LICENSE) covers the adapted models and validation logic.

Use the project launchers to render these files. The placeholders require
private session paths, measured run parameters and verified EVs. No FEAT
kernel is applied. Empty optional slots use shape 10. Their files contain
zero rows.

Each L2 model uses all-ones fixed effects and enables only its reward input
COPE. The selected source number determines the GFEAT child. The fitted
mean inside that child always has COPE number 1. A single eligible Shared
Reward or Trust run bypasses this template. Partial Doors inputs remain L1.

Regenerate the crosswalk with `python code/models.py > docs/contrast-crosswalk.tsv`
from the checkout root. The portable tests compare it against the templates
and check the four primary vectors independently.
