# Scientific motivation and scope

How much do estimates of reward sensitivity depend on the tissue signals
included in the activation model? A later analysis could examine whether
these differences vary with age and whether they recur across paradigms or
visits. The production workflow constructs the measurements for these
questions. A separate [preliminary analysis](p01-group.md) estimates the
paired P1 minus P0 change in the bilateral nucleus accumbens for each
measure. A [follow-up](p01-followup.md) tests the association of this
signed change with age and generates three-pipeline descriptive maps.
Neither analysis tests reliability or within-person aging.

The study brief identifies two motivations.

- [Uppal et al. (2026), denoising across four task paradigms](https://doi.org/10.64898/2026.11.23.768645)
  motivates measuring how tissue regression changes apparent reward
  activation. P3 borrows the anatomical component-selection rule only.
- [Ballard et al. (2025), temporal fMRI dynamics](https://doi.org/10.1101/2025.03.24.645022)
  motivates retaining standard residuals, timing and design provenance.
  This workflow cannot identify dopamine-related signal or determine
  whether a removed component is neural or physiological noise.

A larger estimate does not establish greater validity. Each denoising
variant uses the same smoothed input and task design for a run. Its
contrast variance may change and with it the weight the run receives at
L2. Preserve each constituent COPE, VARCOPE and mask. Estimates from
different variants share observations. They are dependent measurements.

Combined Doors is a single paired-task reward measure. The partner tasks
retain their validated EV structure and summed contrast scaling. There is
no social-minus-nonsocial contrast, cross-paradigm average or cross-visit
fit. No external dataset, latent timing model or pharmacological analysis
is part of this release.
