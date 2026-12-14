# Reward contrasts across three denoising pipelines

**Twelve clusters survived correction across all nine comparisons.** Eight
comparisons had at least one surviving cluster. All 12 were negative, so
the first pipeline in each subtraction had a lower signed reward contrast
in those clusters. Shared Reward P1−P0 was the only comparison with no
survivor (smallest adjusted *p* = 0.0810).

[Download the nine comparisons](comparisons.tsv) · [All 43 spatially significant clusters](clusters.tsv) · [Methods](../../docs/randomise.md)

## What overlapped the nucleus accumbens?

Six surviving clusters intersected the anatomical nucleus accumbens (NAcc).
**P2−P0 showed bilateral overlap in every measure.** Those same clusters
also covered most of the searched brain volume, so their overlap gives
little evidence of anatomical specificity.

| P2−P0 | Left NAcc voxels | Right NAcc voxels | Cluster voxels / mask voxels | Mask covered |
|---|---:|---:|---:|---:|
| Combined Doors | 29 / 35 | 19 / 24 | 51,762 / 53,608 | 96.6% |
| Shared Reward | 14 / 35 | 5 / 31 | 37,259 / 64,561 | 57.7% |
| Trust | 8 / 35 | 5 / 31 | 47,555 / 64,969 | 73.2% |

Each fraction uses voxels actually searched. The complete-coverage mask for
Combined Doors retained 24 of the atlas's 31 right NAcc voxels. The other
two measures retained all 31. All three retained the 35 left voxels.

For the primary **P1−P0** contrast, just one left NAcc voxel in Combined
Doors intersected a surviving cluster. There was no surviving NAcc overlap
in Shared Reward or Trust. The [earlier bilateral NAcc analysis](../../docs/p01-group.md)
tested a different quantity, the participant-level mean change in that
region. It found no significant P1−P0 change in any measure.

## Results by comparison

P0 uses the common nuisance regressors. P1 adds six aCompCor regressors to
P0. P2 adds mean white matter and CSF signals to P0. Each participant
contributes once per measure after averaging matched visits. The measures
use 365, 346 and 342 visits respectively.

| Measure | Difference | People | Spatial hits | Across nine | Min. adjusted *p* | Surviving NAcc L / R |
|---|---|---:|---:|---:|---:|---:|
| Combined Doors | P1−P0 | 338 | 1 | **1** | 0.0009 | 1 / 0 |
| Combined Doors | P2−P0 | 338 | 1 | **1** | 0.0009 | 29 / 19 |
| Combined Doors | P2−P1 | 338 | 9 | **3** | 0.0009 | 15 / 6 |
| Shared Reward | P1−P0 | 346 | 8 | **0** | 0.0810 | — |
| Shared Reward | P2−P0 | 346 | 1 | **1** | 0.0009 | 14 / 5 |
| Shared Reward | P2−P1 | 346 | 3 | **2** | 0.0009 | 0 / 0 |
| Trust | P1−P0 | 342 | 3 | **2** | 0.0072 | 0 / 0 |
| Trust | P2−P0 | 342 | 2 | **1** | 0.0009 | 8 / 5 |
| Trust | P2−P1 | 342 | 15 | **1** | 0.0387 | 0 / 2 |

“Spatial hits” counts clusters passing the two-sided whole-brain test for
that comparison. “Across nine” applies the additional Bonferroni correction.
The last column counts overlapping voxels only in surviving clusters. A dash
means no cluster survived. Counts do not establish significance of the NAcc,
a hemisphere, the peak or any individual voxel.

## All 12 surviving clusters

Coordinates are the signed peak's MNI location in mm. The anatomical
overlap refers to the whole cluster. The two corrections use the same
observed extent, measured in voxels.

| Measure | Difference | Voxels | Peak *t* | MNI x, y, z | Spatial *p* | Adjusted *p* | NAcc L / R |
|---|---|---:|---:|---|---:|---:|---:|
| Combined Doors | P1−P0 | 32,556 | -8.1181 | 44.0, -45.0, 31.95 | 0.0001 | 0.0009 | **1 / 0** |
| Combined Doors | P2−P0 | 51,762 | -9.6683 | 22.4, 9.0, 26.01 | 0.0001 | 0.0009 | **29 / 19** |
| Combined Doors | P2−P1 | 3,214 | -7.2536 | 11.6, -12.6, 2.25 | 0.0001 | 0.0009 | **15 / 6** |
| Combined Doors | P2−P1 | 282 | -4.9843 | 19.7, -36.9, -3.69 | 0.0021 | 0.0189 | 0 / 0 |
| Combined Doors | P2−P1 | 170 | -4.7614 | 54.8, 9.0, 26.01 | 0.0055 | 0.0495 | 0 / 0 |
| Shared Reward | P2−P0 | 37,259 | -6.3001 | -15.4, 11.7, -3.69 | 0.0001 | 0.0009 | **14 / 5** |
| Shared Reward | P2−P1 | 1,270 | -5.6976 | 35.9, -18.0, 23.04 | 0.0001 | 0.0009 | 0 / 0 |
| Shared Reward | P2−P1 | 249 | -5.2517 | -4.6, -28.8, 28.98 | 0.0029 | 0.0261 | 0 / 0 |
| Trust | P1−P0 | 2,071 | -5.2188 | 30.5, -72.0, 46.8 | 0.0008 | 0.0072 | 0 / 0 |
| Trust | P1−P0 | 300 | -4.6781 | 62.9, 6.3, 20.07 | 0.0053 | 0.0477 | 0 / 0 |
| Trust | P2−P0 | 47,555 | -6.7670 | -37.0, -36.9, 23.04 | 0.0001 | 0.0009 | **8 / 5** |
| Trust | P2−P1 | 175 | -4.4128 | 33.2, -9.9, -6.66 | 0.0043 | 0.0387 | **0 / 2** |

## How to read the evidence

The [paired analysis](../../docs/randomise.md#permutation-inference) used FSL
`randomise`, a cluster-forming threshold of |*t*| = 3.1 and 10,000
participant sign assignments. For each assignment, the larger maximum
extent across the two directions entered the reference distribution.
Spatial *p* includes ties. Adjusted *p* is nine times spatial *p*, capped
at one. The cutoff is 0.05. The smallest attainable adjusted *p* is 0.0009.

The 170-voxel Combined Doors P2−P1 cluster just passed (0.0495) and a
165-voxel cluster just missed (0.0504). Their spatial *p* values differ
by one permutation count. Treat that distinction cautiously. A lower
signed contrast alone cannot establish which nuisance model is more valid.

The tables reproduce the [verified aggregate collection](../../docs/randomise.md#check-and-collect-on-linux2)
for the [analysis revision](https://github.com/DVS-Lab/rf1-sra-denoising/commit/6d08cf8c00d006918c0b27fd6f4848523597c543).
The cluster file includes every cluster with spatial *p* ≤ 0.05. Filter
`survives_nine` to 1 for the 12 above. In the comparison file,
`min_p_pair_with_nacc` is the smallest spatial *p* among clusters touching
either NAcc. `NA` means no cluster at the forming threshold touched the
searched NAcc. Maps, individual inputs and logs remain private.
