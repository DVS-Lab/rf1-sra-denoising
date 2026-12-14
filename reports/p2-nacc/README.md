# P2 and bilateral nucleus accumbens reward responses

At the six-test Holm threshold of 0.05, **6 of 6 mean differences** and **0 of 6 age slopes** passed correction. The two questions use separate families.

[Paired estimates](effects.tsv) · [Age models](age.tsv) · [Analysis details](../../docs/p2-nacc.md)

P0 uses the common nuisance regressors. P1 adds six aCompCor terms to P0. P2 adds mean white matter and CSF signals to P0. The reference is the second pipeline in each difference. Negative changes indicate lower signed reward contrasts with P2.

## Bilateral mean change

Participants count once per measure. Intervals are 95% paired bootstrap intervals in COPE units. The two-sided p values use participant sign flips. Compare magnitudes within a measure.

| Measure | Pair | N | Reference | P2 | Change | 95% CI | d_z | p | Holm 3 | Holm 6 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Combined Doors | P2−P0 | 337 | 63.31 | 55.037 | -8.2735 | [-11.395, -5.2846] | -0.28888 | 1e-05 | 3e-05 | 6e-05 |
| Shared Reward | P2−P0 | 346 | 318 | 292.49 | -25.508 | [-40.317, -11.327] | -0.18496 | 0.00045 | 0.0009 | 0.0018 |
| Trust | P2−P0 | 342 | 83.23 | 75.502 | -7.7273 | [-13.016, -2.2633] | -0.15308 | 0.00398 | 0.00398 | 0.01194 |
| Combined Doors | P2−P1 | 337 | 62.872 | 55.037 | -7.8354 | [-12.015, -3.7959] | -0.20335 | 0.00018 | 0.00054 | 0.0009 |
| Shared Reward | P2−P1 | 346 | 309.25 | 292.49 | -16.767 | [-33.195, -0.44709] | -0.10772 | 0.04592 | 0.04592 | 0.04592 |
| Trust | P2−P1 | 342 | 83.906 | 75.502 | -8.4037 | [-15.571, -1.3812] | -0.12477 | 0.02051 | 0.04102 | 0.04102 |

## Does the difference depend on age?

The slope measures change in the signed P2 difference per decade of age. A negative slope means the difference becomes more negative at older ages. The model estimates a between-person association. Missing ages exclude visits from this regression only.

| Measure | Pair | N | Visits | Missing age | Slope | HC3 SE | 95% CI | p | Holm 3 | Holm 6 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Combined Doors | P2−P0 | 333 | 333 | 31 | -0.85394 | 1.116 | [-3.0413, 1.3335] | 0.44418 | 1 | 1 |
| Shared Reward | P2−P0 | 346 | 346 | 0 | -3.7119 | 4.7396 | [-13.001, 5.5776] | 0.43353 | 1 | 1 |
| Trust | P2−P0 | 342 | 342 | 0 | -1.2036 | 1.9124 | [-4.9519, 2.5447] | 0.52912 | 1 | 1 |
| Combined Doors | P2−P1 | 333 | 333 | 31 | -1.4272 | 1.2156 | [-3.8097, 0.95534] | 0.24037 | 0.48075 | 1 |
| Shared Reward | P2−P1 | 346 | 346 | 0 | -7.2695 | 4.5719 | [-16.23, 1.6912] | 0.11182 | 0.33547 | 0.67094 |
| Trust | P2−P1 | 342 | 342 | 0 | -0.072634 | 1.9981 | [-3.9889, 3.8436] | 0.971 | 0.971 | 1 |

Holm 3 adjusts the three measures for each pipeline pair, as in the original P1−P0 analysis. Holm 6 adjusts all six P2 tests within each question. Intervals are per test.

## Sensitivity checks

Eligible, used and L2 are visit counts. Left and right are mean hemisphere changes. Full coverage and L2 only show participants / bilateral change.

| Measure | Pair | Eligible | Used | L2 | Left | Right | Full coverage | L2 only |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Combined Doors | P2−P0 | 365 | 364 | 364 | -8.4689 | -8.0781 | 337 / -8.2735 | 337 / -8.2735 |
| Shared Reward | P2−P0 | 346 | 346 | 315 | -26.825 | -24.191 | 346 / -25.508 | 315 / -24.527 |
| Trust | P2−P0 | 342 | 342 | 302 | -7.9573 | -7.4974 | 342 / -7.7273 | 302 / -6.4197 |
| Combined Doors | P2−P1 | 365 | 364 | 364 | -8.1321 | -7.5386 | 337 / -7.8354 | 337 / -7.8354 |
| Shared Reward | P2−P1 | 346 | 346 | 315 | -15.8 | -17.735 | 346 / -16.767 | 315 / -17.204 |
| Trust | P2−P1 | 342 | 342 | 302 | -8.2774 | -8.53 | 342 / -8.4037 | 302 / -10.052 |

Age sensitivity analyses show participants / slope per decade.

| Measure | Pair | Baseline only | L2 only |
|---|---|---:|---:|
| Combined Doors | P2−P0 | 333 / -0.85394 | 333 / -0.85394 |
| Shared Reward | P2−P0 | 346 / -3.7119 | 315 / -2.8804 |
| Trust | P2−P0 | 342 / -1.2036 | 302 / -2.0265 |
| Combined Doors | P2−P1 | 333 / -1.4272 | 333 / -1.4272 |
| Shared Reward | P2−P1 | 346 / -7.2695 | 315 / -5.9493 |
| Trust | P2−P1 | 342 / -0.072634 | 302 / -0.61515 |

The anatomical ROI is independent of the whole-brain clusters. These exploratory comparisons cannot establish whether a pipeline removed noise or meaningful signal.
