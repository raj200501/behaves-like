Produced by `behaves-like bench --budget 400 --runs 3` on 2026-12-30 (Linux-6.18.44-fc-v5796-x86_64-with-glibc2.39, 4 CPUs (Intel(R) Xeon(R) Processor @ 2.10GHz), 15.7 GiB RAM, Python 3.13.18, behaves-like 0.1.0).

Fixture programs: calc (14 divergent, 1 equivalent), colcut (8 divergent, 1 equivalent), csv2json (11 divergent, 1 equivalent), datefmt (12 divergent, 1 equivalent), json2csv (9 divergent, 1 equivalent), linesort (11 divergent, 2 equivalent), tmpl (13 divergent, 1 equivalent), wordcount (13 divergent, 2 equivalent).

Share of planted divergences detected within an input budget (mean over variants and 3 runs):

| strategy | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| novelty | 0.645 | 0.722 | 0.802 | 0.846 | 0.883 |
| random | 0.615 | 0.700 | 0.802 | 0.865 | 0.890 |

Detected at budget 400, by subtlety of the planted divergence:

| strategy | subtlety 1 | subtlety 2 | subtlety 3 |
|---|---|---|---|
| novelty | 1.000 (11 variants) | 0.939 (49 variants) | 0.753 (31 variants) |
| random | 1.000 (11 variants) | 0.952 (49 variants) | 0.753 (31 variants) |

Behavior classes exercised (mean over programs and runs):

| strategy | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| novelty | 17.542 | 29.667 | 50.042 | 81.583 | 130.083 |
| random | 17.792 | 29.625 | 48.208 | 77.792 | 123.000 |

Detected at budget 400, by category of the planted divergence:

| category | variants | novelty | random |
|---|---|---|---|
| edge-case | 25 | 0.853 | 0.840 |
| error-handling | 16 | 0.917 | 0.896 |
| flag-handling | 21 | 0.905 | 0.905 |
| large-input | 10 | 0.733 | 0.867 |
| ordering | 9 | 0.889 | 0.889 |
| trailing-newline | 10 | 1.000 | 1.000 |

Detection at budget 400 in each run (all programs): novelty 0.890, 0.868, 0.890; random 0.890, 0.890, 0.890.

Of 91 planted divergences, 77 were detected in every run of both strategies; 3 were detected in more runs by novelty than by random and 4 in more runs by random. Detected in no run of either strategy: datefmt/v2-century-leap-day-accepted, json2csv/v7-big-integers-through-float, tmpl/v12-filters-right-to-left, tmpl/v2-vars-file-beats-define, tmpl/v3-first-define-wins, tmpl/v9-trim-strips-all-whitespace, wordcount/v9-cluster-error-names-argument.

New behavior classes per hundred inputs (saturation; mean over programs and runs):

| strategy | 1-100 | 101-200 | 201-300 | 301-400 |
|---|---|---|---|---|
| novelty | 50.042 | 31.542 | 25.542 | 22.958 |
| random | 48.208 | 29.583 | 23.833 | 21.375 |

Per program at budget 400 (mean over 3 runs): planted divergences detected and behavior classes exercised.

| program | variants | detected, novelty | detected, random | classes, novelty | classes, random |
|---|---|---|---|---|---|
| calc | 14 | 14.000 | 14.000 | 124.000 | 125.333 |
| colcut | 8 | 8.000 | 8.000 | 123.333 | 120.333 |
| csv2json | 11 | 11.000 | 11.000 | 62.000 | 50.667 |
| datefmt | 12 | 11.000 | 10.333 | 260.333 | 239.333 |
| json2csv | 9 | 8.000 | 8.000 | 133.667 | 136.667 |
| linesort | 11 | 10.333 | 10.333 | 171.667 | 156.000 |
| tmpl | 13 | 6.667 | 7.333 | 91.333 | 90.333 |
| wordcount | 13 | 11.333 | 12.000 | 74.333 | 65.333 |

False alarms on equivalent implementations (60 gradings, 24000 inputs):

| comparison | gradings flagged | inputs flagged |
|---|---|---|
| learned masks and confirmation runs (`compare`) | 0 | 0 |
| learned masks only (`replay` without `--reference`) | 0 | 0 |
| raw output, no masks (`--no-mask`) | 36 | 2494 |

Mean width of the 95 % bootstrap interval for divergent candidates (novelty strategy; candidates with a perfect score at that budget are left out, their interval has width 0):

| interval | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| class score | 0.273 | 0.207 | 0.157 | 0.128 | 0.105 |
| case agreement | 0.211 | 0.142 | 0.097 | 0.068 | 0.047 |

Minimized reproducers (novelty, seed 0, budget 400): 140 findings for 81 variants after deduplication; median size 13.000 units, from a median of 48.000 before shrinking; largest 8582; 131 of 140 one-minimal; median 68.500 predicate tests each.

Run time: 290625 program runs for exploration and grading (exploration 1154.5 s, grading 2446.5 s; 80.700 runs per second), 28050 more for minimization (758.9 s). The seconds are summed over tasks that ran 3 at a time; the whole benchmark took 3507.0 s of wall-clock time.
