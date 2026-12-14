# Consolidate the original three-pipeline reward analyses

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
