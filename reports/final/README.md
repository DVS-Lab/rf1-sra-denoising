# Compare all four pipelines on matched reward observations

[Download the self-contained report](report.html) and open it locally. [Methods](methods.md) · [Tables](tables/) · [Figures](figures/) · [Checksums](SHA256SUMS)

## Combined Doors

The mean shift was -11.45 COPE units (participant bootstrap 95% CI -14.03 to -8.92). 99.9% of voxels and 71.3% of participant means were negative. A constant shift accounts for 77.2% of the map’s mean squared change. Mean changes were -11.43 where P0 was positive and -12.07 where P0 was negative. Both moved downward, inconsistent with pure proportional shrinkage toward zero. The offset model has the smaller residual. Allowing both an offset and a scale leaves an RMS residual of 5.40. In the matched multi-run subset the equal-L1 shift was -11.24 and the fixed-L2 shift was -11.45.

## Shared Reward

The mean shift was -30.70 COPE units (participant bootstrap 95% CI -43.63 to -17.71). 99.3% of voxels and 61.6% of participant means were negative. A constant shift accounts for 72.9% of the map’s mean squared change. Mean changes were -31.13 where P0 was positive and -23.91 where P0 was negative. Both moved downward, inconsistent with pure proportional shrinkage toward zero. The offset model has the smaller residual. Allowing both an offset and a scale leaves an RMS residual of 16.90. In the matched multi-run subset the equal-L1 shift was -29.99 and the fixed-L2 shift was -30.49.

## Trust

The mean shift was -11.40 COPE units (participant bootstrap 95% CI -15.40 to -7.30). 99.1% of voxels and 62.6% of participant means were negative. A constant shift accounts for 75.5% of the map’s mean squared change. Mean changes were -11.60 where P0 was positive and -10.23 where P0 was negative. Both moved downward, inconsistent with pure proportional shrinkage toward zero. The offset model has the smaller residual. Allowing both an offset and a scale leaves an RMS residual of 6.04. In the matched multi-run subset the equal-L1 shift was -10.04 and the fixed-L2 shift was -9.62.

These are descriptive checks on the original P2 minus P0 results. Spatial centering does not replace the original inference. Additional permutation tests are deferred.

## Matched NAcc results

| Sample | Measure | Pair | N | Change | 95% CI | Holm p |
|---|---|---|---:|---:|---:|---:|
| original | Combined Doors | P1-P0 | 337 | -0.438 | -4.649 to 3.899 | 1 |
| original | Combined Doors | P2-P0 | 337 | -8.274 | -11.395 to -5.285 | 6e-05 |
| original | Combined Doors | P2-P1 | 337 | -7.835 | -12.015 to -3.796 | 0.0009 |
| original | Shared Reward | P1-P0 | 346 | -8.740 | -27.814 to 10.850 | 1 |
| original | Shared Reward | P2-P0 | 346 | -25.508 | -40.317 to -11.327 | 0.0018 |
| original | Shared Reward | P2-P1 | 346 | -16.767 | -33.195 to -0.447 | 0.04592 |
| original | Trust | P1-P0 | 342 | 0.676 | -7.343 to 8.755 | 1 |
| original | Trust | P2-P0 | 342 | -7.727 | -13.016 to -2.263 | 0.01194 |
| original | Trust | P2-P1 | 342 | -8.404 | -15.571 to -1.381 | 0.04102 |
| four | Combined Doors | P1-P0 | 245 | -2.307 | -6.459 to 1.827 | 1 |
| four | Combined Doors | P2-P0 | 245 | -7.826 | -10.566 to -5.123 | 0.00018 |
| four | Combined Doors | P2-P1 | 245 | -5.519 | -9.685 to -1.433 | 0.1434 |
| four | Combined Doors | P3-P0 | 245 | -5.126 | -9.879 to -0.564 | 0.4235 |
| four | Combined Doors | P3-P1 | 245 | -2.819 | -5.602 to -0.119 | 0.6023 |
| four | Combined Doors | P3-P2 | 245 | 2.700 | -1.584 to 6.913 | 1 |
| four | Shared Reward | P1-P0 | 278 | -6.919 | -27.276 to 13.275 | 1 |
| four | Shared Reward | P2-P0 | 278 | -15.260 | -31.162 to 0.317 | 0.6839 |
| four | Shared Reward | P2-P1 | 278 | -8.341 | -25.496 to 9.470 | 1 |
| four | Shared Reward | P3-P0 | 278 | -26.092 | -57.985 to 2.988 | 0.8407 |
| four | Shared Reward | P3-P1 | 278 | -19.174 | -42.036 to -0.073 | 0.6976 |
| four | Shared Reward | P3-P2 | 278 | -10.832 | -36.314 to 12.021 | 1 |
| four | Trust | P1-P0 | 282 | 4.686 | -3.367 to 12.935 | 1 |
| four | Trust | P2-P0 | 282 | -6.709 | -11.386 to -2.149 | 0.07392 |
| four | Trust | P2-P1 | 282 | -11.395 | -18.653 to -4.240 | 0.03604 |
| four | Trust | P3-P0 | 282 | -0.628 | -9.064 to 7.897 | 1 |
| four | Trust | P3-P1 | 282 | -5.314 | -11.327 to 0.248 | 0.7259 |
| four | Trust | P3-P2 | 282 | 6.081 | -1.532 to 13.760 | 0.967 |
