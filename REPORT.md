# AI-Fabric-Bench report

`make report` writes this file from 252 files `runs/<id>/run.json`. Do not edit it.

JCT is the time one iteration of a collective takes. The JCT ratio divides it by the best time the links allow, so 1.00 is perfect and 2.00 is twice as long.

- [REAL]: measured in the Linux kernel, such as queues, routes, drops and clocks
- [EMULATED]: our Python agents play the RDMA NIC and DCQCN over that kernel
- [SIMULATED]: from the C simulator, which is the only place with PFC

## Headline

| Scenario | JCT ratio | Data packets lost per run |
| --- | --- | --- |
| Ring along the rails, no spine involved | 1.00 [EMULATED] | 0 [EMULATED] |
| Ring in rank order, ECMP picks the paths | 2.20 [EMULATED] | 0 [EMULATED] |
| Same, all four flows hashed onto one spine | 4.00 [EMULATED] | 0 [EMULATED] |
| Same, 16 queue pairs per flow | 1.28 [EMULATED] | 0 [EMULATED] |
| Same, source ports picked by path | 1.00 [EMULATED] | 0 [EMULATED] |
| Incast 4:1, no congestion control | did not finish, above 47 [EMULATED] | 4734711 [EMULATED] |
| Incast 4:1, DCQCN that marks late | 1.16 [EMULATED] | 4937 [EMULATED] |
| Incast 4:1, DCQCN as published | 1.09 [EMULATED] | 0 [EMULATED] |
| Incast 4:1, DCQCN tuned | 1.09 [EMULATED] | 2 [EMULATED] |
| Incast 4:1, receiver hands out credits | 1.02 [EMULATED] | 0 [EMULATED] |
| Incast 7:1 with PFC | 1.00 [SIMULATED] | 0 [SIMULATED] |
| Bystander of a 5:1 incast with PFC (50% is fair) | gets 18% of the line rate [SIMULATED] | 0 [SIMULATED] |

## Read this before quoting a number

- The draft asks for 100 iterations. The baseline measures 100, ECMP runs 25 (a run's paths are fixed, so the spread is across seeds) and incast runs 50. Each discards 5 warm-up iterations first.
- The JCT ratio has compute time on both sides, as the draft defines it. For incast that hides part of the slowdown, so the tables also give the ratio without it.
- Round trips do not scale. 8 us on a 40 Gbit/s fabric would be 3.2 ms here, but a marked packet leads to a rate cut after 0.11 ms [EMULATED]. With a CNP every 20 ms that makes the DCQCN loop 13% faster than a scaled real one.
- Linux RED spaces its marks out, a switch ASIC tosses a coin per packet.
- The retransmission timeout is the scaled 250 us, or the time a full queue needs to drain where that is longer (`nocc-deep`, the Kmin sweep). With the short one, senders resend packets that are only waiting, until the deep queue overflows too.
- The ring's roofline has no ACKs on the data links, because in both rings a GPU that sends over the fabric receives over NVLink.
- Nothing here says how fast real RDMA hardware is.

## Baseline: ring AllReduce along the rails

Neighbours in this ring are on the same leaf or in the same server, so no data crosses a spine and nothing can collide. It is the ring at its best.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ring-rail | 1 to 5 | 1.000 (exact) | 1.001 | 0.000 | 0.04% | 1.001 to 1.002 | 1.001 | 1.004 | 1.006 |

- Slowest single iteration: 1.025 x the roofline [EMULATED]
- Bus bandwidth: 94.52 Mbit/s, 94.5% of the line rate and 99.9% of what headers leave of it [EMULATED]
- Data packets lost 0 [EMULATED], ECN marks 0 [REAL], retransmits 0 [EMULATED]

## ECMP collisions

This ring visits the GPUs in rank order, which sends four of its eight flows across the spines, all from leaf1. Linux picks a spine per flow by hashing addresses and ports. Two flows on one uplink take twice as long, and every other rank waits for them.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ecmp-random-q1 | 1 to 20 | 2.125 (exact, all outcomes) | 2.198 | 0.410 | 18.67% (above 5%) | 2.048 to 2.398 | 2.000 | 3.011 | 3.022 |
| ecmp-worst | 1 to 3 | 4.000 (exact) | 4.000 | 0.000 | 0.00% | 4.000 to 4.000 | 4.000 | 4.000 | 4.001 |
| ecmp-aware | 1 to 5 | 1.000 (exact) | 1.002 | 0.001 | 0.05% | 1.002 to 1.002 | 1.001 | 1.007 | 1.010 |
| ecmp-random-q2 | 1 to 10 | 1.775 (Monte Carlo, 1000 draws) | 1.948 | 0.284 | 14.56% (above 5%) | 1.797 to 2.099 | 1.994 | 2.499 | 2.528 |
| ecmp-random-q4 | 1 to 10 | 1.542 (Monte Carlo, 1000 draws) | 1.549 | 0.158 | 10.18% (above 5%) | 1.450 to 1.649 | 1.501 | 1.792 | 1.806 |
| ecmp-random-q8 | 1 to 10 | 1.381 (Monte Carlo, 1000 draws) | 1.362 | 0.181 | 13.27% (above 5%) | 1.262 to 1.474 | 1.375 | 1.629 | 1.635 |
| ecmp-random-q16 | 1 to 10 | 1.263 (Monte Carlo, 1000 draws) | 1.281 | 0.159 | 12.43% (above 5%) | 1.194 to 1.381 | 1.250 | 1.625 | 1.625 |
| ecmp-random-q1-paper | 1 to 20 | none | 2.323 | 0.426 | 18.34% (above 5%) | 2.156 to 2.519 | 2.135 | 3.237 | 3.390 |
| ecmp-random-q1-tuned | 1 to 20 | none | 2.261 | 0.425 | 18.81% (above 5%) | 2.104 to 2.467 | 2.066 | 3.133 | 3.224 |
| a2a-1to1-random | 1 to 5 | 1.023 (Monte Carlo, 1000 draws) | 1.043 | 0.002 | 0.20% | 1.042 to 1.045 | 1.042 | 1.064 | 1.073 |
| a2a-2to1-random | 1 to 5 | 1.786 (Monte Carlo, 1000 draws) | 1.799 | 0.297 | 16.53% (above 5%) | 1.533 to 1.999 | 1.998 | 2.000 | 2.000 |
| a2a-2to1-aware | 1 to 5 | 1.000 (exact) | 1.043 | 0.001 | 0.08% | 1.043 to 1.044 | 1.041 | 1.063 | 1.070 |

CV above 5%: ecmp-random-q1, ecmp-random-q2, ecmp-random-q4, ecmp-random-q8, ecmp-random-q16, ecmp-random-q1-paper, ecmp-random-q1-tuned, a2a-2to1-random (every seed draws other paths, so compare each run with its own prediction).

Before each run, probes find the spine of every source port. The fluid model turns those paths into a prediction for that very run. MMR (busiest uplink over the mean) and JFI (Jain's fairness) come from the byte counters of the uplinks.

| Scenario | Predicted for the paths taken [SIMULATED] | JCT ratio [EMULATED] | Uplink MMR [REAL] | Uplink JFI [REAL] | Bus bandwidth over line rate [EMULATED] | Data lost [EMULATED] | Largest queue, KB [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ecmp-random-q1 | 2.200 | 2.198 | 2.200 | 0.580 | 44.2% | 0 | 3595 |
| ecmp-worst | 4.000 | 4.000 | 4.000 | 0.250 | 23.7% | 0 | 3601 |
| ecmp-aware | 1.000 | 1.002 | 1.000 | 1.000 | 94.4% | 0 | 2 |
| ecmp-random-q2 | 1.950 | 1.948 | 1.950 | 0.702 | 49.6% | 0 | 2450 |
| ecmp-random-q4 | 1.550 | 1.549 | 1.550 | 0.847 | 61.7% | 0 | 1671 |
| ecmp-random-q8 | 1.363 | 1.362 | 1.363 | 0.911 | 70.6% | 0 | 1171 |
| ecmp-random-q16 | 1.281 | 1.281 | 1.281 | 0.955 | 74.8% | 0 | 970 |
| ecmp-random-q1-paper | 2.200 | 2.323 | 2.200 | 0.580 | 41.8% | 0 | 613 |
| ecmp-random-q1-tuned | 2.200 | 2.261 | 2.200 | 0.580 | 43.0% | 0 | 146 |
| a2a-1to1-random | 1.000 | 1.043 | 1.633 | 0.808 | 105.7% | 0 | 5 |
| a2a-2to1-random | 1.800 | 1.799 | 1.633 | 0.808 | 62.8% | 0 | 3282 |
| a2a-2to1-aware | 1.000 | 1.043 | 1.000 | 1.000 | 105.6% | 0 | 4 |

Largest gap between a run and its own prediction, over 83 runs without congestion control: 4.5% [EMULATED]

![JCT ratio by queue pairs per flow](docs/img/ecmp_by_q.png)

![Measured against predicted ratio, per run](docs/img/ecmp_fluid.png)

## Congestion control under incast

N senders write 2 MiB each to gpu00 at the same moment, then compute for 100 ms and do it again. The profiles: `nocc` sends at line rate into a 1 MB buffer, `nocc-deep` into 6 MB, `late` is DCQCN with marking from 75% of the buffer, `paper` is DCQCN with the published settings, `tuned` reacts and recovers faster, and `admission` adds credits handed out by the receiver.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| incast2-nocc | 1 to 3 | none | 2.526 | 0.095 | 3.74% | 2.422 to 2.606 | 2.520 | 3.265 | 3.838 |
| incast2-nocc-deep | 1 to 3 | none | 1.002 | 0.000 | 0.01% | 1.001 to 1.002 | 1.001 | 1.002 | 1.002 |
| incast2-late | 1 to 3 | none | 1.038 | 0.000 | 0.00% | 1.038 to 1.038 | 1.001 | 1.303 | 1.512 |
| incast2-paper | 1 to 3 | 2.900 (prototype) | 1.068 | 0.020 | 1.90% | 1.048 to 1.089 | 1.054 | 1.189 | 1.271 |
| incast2-tuned | 1 to 3 | 1.150 (prototype) | 1.077 | 0.003 | 0.30% | 1.075 to 1.081 | 1.079 | 1.108 | 1.130 |
| incast2-admission | 1 to 3 | none | 1.034 | 0.002 | 0.15% | 1.033 to 1.035 | 1.032 | 1.047 | 1.055 |
| incast4-nocc | 1 to 3 | none | above 47 | did not finish | none | none | none | none | none |
| incast4-nocc-deep | 1 to 3 | none | 1.062 | 0.053 | 4.96% | 1.001 to 1.092 | 1.022 | 1.524 | 1.524 |
| incast4-late | 1 to 3 | none | 1.158 | 0.004 | 0.34% | 1.154 to 1.162 | 1.095 | 1.372 | 1.571 |
| incast4-paper | 1 to 3 | 3.800 (prototype) | 1.091 | 0.013 | 1.22% | 1.078 to 1.105 | 1.081 | 1.187 | 1.305 |
| incast4-paper-8m | 1 to 3 | none | 1.088 | 0.009 | 0.86% | 1.077 to 1.094 | 1.082 | 1.174 | 1.197 |
| incast4-tuned | 1 to 3 | 1.150 (prototype) | 1.094 | 0.001 | 0.09% | 1.093 to 1.095 | 1.092 | 1.123 | 1.137 |
| incast4-admission | 1 to 3 | none | 1.023 | 0.001 | 0.09% | 1.022 to 1.024 | 1.023 | 1.034 | 1.040 |
| incast7-nocc | 1 to 3 | none | above 187 | did not finish | none | none | none | none | none |
| incast7-nocc-deep | 1 to 3 | none | 1.533 | 0.399 | 26.02% (above 5%) | 1.298 to 1.993 | 1.295 | 2.175 | 2.278 |
| incast7-late | 1 to 3 | none | 1.222 | 0.007 | 0.54% | 1.215 to 1.228 | 1.257 | 1.356 | 1.404 |
| incast7-paper | 1 to 3 | 2.400 (prototype) | 1.151 | 0.017 | 1.50% | 1.139 to 1.171 | 1.141 | 1.248 | 1.304 |
| incast7-tuned | 1 to 3 | none | 1.221 | 0.006 | 0.47% | 1.215 to 1.225 | 1.219 | 1.246 | 1.256 |
| incast7-admission | 1 to 3 | none | 1.001 | 0.000 | 0.00% | 1.001 to 1.001 | 1.001 | 1.001 | 1.001 |
| sweep-kmin-5000 | 1 to 3 | none | 1.102 | 0.006 | 0.55% | 1.096 to 1.108 | 1.086 | 1.221 | 1.278 |
| sweep-kmin-100000 | 1 to 3 | none | 1.084 | 0.027 | 2.46% | 1.066 to 1.114 | 1.072 | 1.175 | 1.242 |
| sweep-kmin-1000000 | 1 to 3 | none | 1.019 | 0.011 | 1.07% | 1.007 to 1.027 | 1.001 | 1.086 | 1.119 |
| sweep-kmin-5000000 | 1 to 3 | none | 1.001 | 0.000 | 0.00% | 1.001 to 1.001 | 1.001 | 1.001 | 1.002 |

CV above 5%: incast7-nocc-deep (cause not isolated).

`dcqcn-check-2to1` has no ratio because it only checks the accounting. In its run the switch marked 289 packets [REAL] and the receiver counted 289 [EMULATED].

The predictions marked prototype come from a Python model written before the lab existed.

Without an end: `incast4-nocc`, `incast7-nocc`. The receiver sends one NAK per missing packet. When the resent packet is dropped as well, only the timeout helps, and four senders at line rate drop most of what they resend. Each of these runs was cut off at three times its ideal duration plus 30 s. Their ratio is a lower bound, and they are in no other mean.

The published DCQCN settings did not over-react here, although the prototype said they would: 4:1 takes 1.09 [EMULATED] times the ideal time, and 1.09 [EMULATED] with 8 MiB per sender. Only the first iteration is slow, 3.59 [EMULATED]. A queue pair starts with alpha = 1, and what it has learned by then stays with it for the rest of the run.

The tuned settings were meant to lose nothing up to 4:1. At 4:1 they lost 7 of 1352433 data packets in 3 runs [EMULATED].

Counts below are means per run. Queue depth is sampled every 20 ms, so the peak is a lower bound. Lost data is what the agents sent minus what arrived. One-way delay is arrival minus the send time inside the packet. The first iteration belongs to the warm-up and is in no mean: its queue pairs are new, so DCQCN still has alpha = 1 and halves the rate at every CNP. The ratio of that column leaves compute time out.

### Incast 2:1

| Profile | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nocc | 2.53 | 2.96 | 2.77 | 352632 | 791549 | 724 | 384 | 0 | 0 | 1000 | 1000 | 80.5 | 80.9 |
| nocc-deep | 1.00 | 1.00 | 1.00 | 0 | 0 | 0 | 0 | 0 | 0 | 2186 | 2215 | 89.3 | 176.1 |
| late | 1.04 | 1.05 | 4.89 | 672 | 1577 | 2 | 0 | 2811 | 141 | 928 | 1000 | 24.2 | 75.7 |
| paper | 1.07 | 1.09 | 2.24 | 0 | 0 | 0 | 0 | 652 | 241 | 36 | 261 | 1.3 | 3.2 |
| tuned | 1.08 | 1.10 | 1.11 | 0 | 0 | 0 | 0 | 64238 | 4144 | 198 | 261 | 0.7 | 16.9 |
| admission | 1.03 | 1.04 | 1.07 | 0 | 0 | 0 | 0 | 30651 | 4057 | 52 | 53 | 1.0 | 4.7 |

### Incast 4:1

| Profile | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nocc | above 47 | above 54 | did not finish | 4734711 | 6585143 | 2415 | 5194 | 0 | 0 | 1000 | 1000 | 80.7 | 107.7 |
| nocc-deep | 1.06 | 1.07 | 1.02 | 21910 | 29289 | 142 | 5 | 0 | 0 | 5477 | 5477 | 232.1 | 496.7 |
| late | 1.16 | 1.18 | 3.89 | 4937 | 30451 | 106 | 35 | 37690 | 775 | 999 | 1000 | 5.5 | 80.2 |
| paper | 1.09 | 1.10 | 3.59 | 0 | 204 | 0 | 8 | 2726 | 1105 | 112 | 828 | 2.1 | 9.4 |
| tuned | 1.09 | 1.11 | 1.09 | 2 | 251 | 1 | 0 | 189270 | 21318 | 764 | 930 | 3.0 | 62.6 |
| admission | 1.02 | 1.03 | 1.02 | 0 | 0 | 0 | 0 | 81183 | 19145 | 52 | 53 | 2.0 | 4.7 |

### Incast 7:1

| Profile | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nocc | above 187 | above 202 | did not finish | 15567807 | 18459707 | 3098 | 15777 | 0 | 0 | 1000 | 1000 | 107.3 | 163.2 |
| nocc-deep | 1.53 | 1.58 | 1.55 | 340619 | 796389 | 807 | 55 | 0 | 0 | 6000 | 6000 | 412.6 | 705.7 |
| late | 1.22 | 1.24 | 2.52 | 14963 | 90720 | 490 | 211 | 107249 | 3256 | 1000 | 1000 | 12.1 | 80.2 |
| paper | 1.15 | 1.16 | 2.34 | 1060 | 2436 | 8 | 25 | 51911 | 3468 | 255 | 1000 | 1.0 | 21.0 |
| tuned | 1.22 | 1.24 | 1.17 | 59568 | 169538 | 629 | 347 | 606148 | 81005 | 1000 | 1000 | 5.2 | 85.3 |
| admission | 1.00 | 1.00 | 1.00 | 0 | 0 | 0 | 0 | 273466 | 49050 | 52 | 53 | 4.1 | 4.7 |

### Incast 4:1, paper timers, 12 MB buffer, by marking threshold

| Kmin | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 KB | 1.10 | 1.12 | 3.69 | 0 | 0 | 0 | 0 | 3072 | 1115 | 117 | 967 | 2.1 | 10.0 |
| 100 KB | 1.08 | 1.10 | 3.63 | 0 | 0 | 0 | 0 | 4034 | 1022 | 187 | 1043 | 8.0 | 15.4 |
| 1000 KB | 1.02 | 1.02 | 1.00 | 0 | 0 | 0 | 0 | 6853 | 926 | 1915 | 5718 | 72.1 | 236.3 |
| 5000 KB | 1.00 | 1.00 | 1.00 | 0 | 0 | 0 | 0 | 209 | 178 | 5795 | 5880 | 259.5 | 523.7 |

The 6 MB queue of `nocc-deep` takes 480 ms to drain when it is full.

![Incast ratio by profile](docs/img/incast_ratio.png)

![Queue depth and one-way delay at 4:1](docs/img/incast_cdf.png)

### Fairness

Two long flows share the way into gpu00, then two more join.

| Scenario | Watched for, s | Time to within 10% of a fair share, s, by seed [EMULATED] |
| --- | --- | --- |
| converge-paper | 5 | never, never, never |
| converge-tuned | 5 | 0.7, 0.4, 0.5 |

## What PFC would have done

Linux veth links have no PAUSE frames, so PFC exists only in the simulator (`sim/src`). It reproduces a pause timeline calculated by hand to the picosecond (`make sim-test`), and with PFC off it has to agree with the lab first:

| Lab scenario | Seed | JCT ratio in the lab [EMULATED] | JCT ratio [SIMULATED] | Gap [SIMULATED] |
| --- | --- | --- | --- | --- |
| ecmp-random-q1 | 1 | 2.000 | 2.000 | -0.0% |
| ecmp-random-q1 | 2 | 1.997 | 1.997 | -0.0% |
| ecmp-random-q1 | 3 | 2.000 | 2.000 | -0.0% |
| ecmp-random-q1 | 4 | 1.997 | 1.997 | -0.0% |
| ecmp-random-q1 | 5 | 1.997 | 1.997 | +0.0% |
| incast4-nocc | 1 | above 67 | above 101 | neither finished |
| incast4-nocc | 2 | above 40 | above 40 | neither finished |
| incast4-nocc | 3 | above 34 | above 40 | neither finished |
| incast4-paper | 1 | 1.078 | 1.109 | +2.9% |
| incast4-paper | 2 | 1.105 | 1.127 | +2.1% |
| incast4-paper | 3 | 1.090 | 1.111 | +1.9% |
| incast4-tuned | 1 | 1.095 | 1.103 | +0.7% |
| incast4-tuned | 2 | 1.093 | 1.103 | +0.9% |
| incast4-tuned | 3 | 1.095 | 1.102 | +0.7% |

With PFC on, a port asks for a pause at 20 KB of stored input and lets go at 10 KB:

| Scenario | JCT ratio [SIMULATED] | Drops [SIMULATED] | PAUSE frames per run [SIMULATED] | Most paused port [SIMULATED] |
| --- | --- | --- | --- | --- |
| sim-pfc-incast2-nodcqcn | 1.001 | 0 | 22000 | 40% of the time |
| sim-pfc-incast2-paper | 1.027 | 0 | 8943 | 30% of the time |
| sim-pfc-incast2-tuned | 1.046 | 0 | 8935 | 18% of the time |
| sim-pfc-incast4-nodcqcn | 1.000 | 0 | 40993 | 66% of the time |
| sim-pfc-incast4-paper | 1.053 | 0 | 24939 | 43% of the time |
| sim-pfc-incast4-tuned | 1.064 | 0 | 32744 | 46% of the time |
| sim-pfc-incast7-nodcqcn | 1.000 | 0 | 76886 | 79% of the time |
| sim-pfc-incast7-paper | 1.008 | 0 | 79054 | 74% of the time |
| sim-pfc-incast7-tuned | 1.018 | 0 | 63131 | 61% of the time |

The victim: gpu01 sends to gpu30, which nobody else uses, over the spine that gpu11's incast flow also takes. Half of the line rate would be fair.

| DCQCN | PFC | Victim, share of line rate [SIMULATED] | Incast, share of line rate [SIMULATED] | Drops [SIMULATED] | PAUSE frames [SIMULATED] |
| --- | --- | --- | --- | --- | --- |
| none | on | 18% | 100% | 0 | 2746 |
| none | off | 4% | 100% | 112747 | 0 |
| tuned | on | 64% | 97% | 0 | 885 |
| tuned | off | 76% | 94% | 0 | 0 |

N senders into one 40 Gbit/s port, no DCQCN (Section 7.2 of the draft, XON not counted):

| Senders | PAUSE frames per second and hop [SIMULATED] | Time paused [SIMULATED] | Drops [SIMULATED] | Bottleneck used [SIMULATED] |
| --- | --- | --- | --- | --- |
| 2 | 82500 | 50.6% | 0 | 100.0% |
| 4 | 48188 | 75.3% | 0 | 100.0% |
| 8 | 24138 | 87.6% | 0 | 100.0% |
| 16 | 12112 | 93.8% | 0 | 100.0% |
| 32 | 6100 | 96.9% | 0 | 100.0% |
| 64 | 3094 | 98.4% | 0 | 100.0% |

![PAUSE frames by number of senders](docs/img/pause_by_n.png)

## Invalid runs

A run is thrown away when the CPU, a socket or an emulated NIC got in its way, or when data took other paths than the probes. None of them enters a number above.

- `ecmp-random-q1-paper-s1-20261225T002648`: rank 7 loop lag 6.3 ms, limit 5 [REAL]
- `ecmp-random-q16-s10-20261225T002553`: rank 3 loop lag 5.2 ms, limit 5 [REAL]
- `incast4-tuned-s1-20261224T204128`: rank 0: OSError: [Errno 98] Address already in use (and 4 like it) [REAL]
- `incast4-tuned-s1-20261224T204131`: rank 0: OSError: [Errno 98] Address already in use (and 4 like it) [REAL]
- `incast7-nocc-s1-20261224T202200`: rank 0: timed out: 378 sends and 385 receives open (and 7 like it); rank 1 loop lag 7.6 ms, limit 5 (and 3 like it) [REAL]
- `incast7-nocc-s2-20261224T190009`: rank 0: timed out: 378 sends and 385 receives open (and 7 like it); rank 4 loop lag 5.0 ms, limit 5 (and 1 like it) [REAL]
- `incast7-nocc-s2-20261224T203444`: rank 0: timed out: 378 sends and 385 receives open (and 7 like it); rank 6 loop lag 8.1 ms, limit 5 [REAL]
- `incast7-nocc-s3-20261224T191253`: rank 0: timed out: 378 sends and 385 receives open (and 7 like it); rank 2 loop lag 6.5 ms, limit 5 (and 4 like it) [REAL]
- `incast7-tuned-s1-20261224T193040`: rank 0: timed out: 266 sends and 273 receives open (and 7 like it); gpu01 SndbufErrors rose by 73273 (and 6 like it) [REAL]

Earlier versions of the code produced 94, not listed here.

## Ranks and rails

| Rank | GPU | Server | Rail and leaf | Fabric address | NVLink peer |
| --- | --- | --- | --- | --- | --- |
| 0 | gpu00 | 0 | 0, leaf0 | 10.2.0.1 | gpu01 |
| 1 | gpu01 | 0 | 1, leaf1 | 10.2.1.1 | gpu00 |
| 2 | gpu10 | 1 | 0, leaf0 | 10.2.0.3 | gpu11 |
| 3 | gpu11 | 1 | 1, leaf1 | 10.2.1.3 | gpu10 |
| 4 | gpu20 | 2 | 0, leaf0 | 10.2.0.5 | gpu21 |
| 5 | gpu21 | 2 | 1, leaf1 | 10.2.1.5 | gpu20 |
| 6 | gpu30 | 3 | 0, leaf0 | 10.2.0.7 | gpu31 |
| 7 | gpu31 | 3 | 1, leaf1 | 10.2.1.7 | gpu30 |

## Scaling

Time in the lab runs 400 times slower than on a 40 Gbit/s fabric (s = 1/400) and bytes stay as they are, so queues hold the same number of bytes.

| Setting | At 40 Gbit/s | Rule | In this lab |
| --- | --- | --- | --- |
| Link rate | 40 Gbit/s | s x | 100 Mbit/s |
| Alpha timer K | 55 us | / s | 22 ms |
| Increase timer T | 55 us | / s | 22 ms |
| CNP interval | 50 us | / s | 20 ms |
| Additive step | 40 Mbit/s | s x | 100 kbit/s |
| Hyper step | 400 Mbit/s | s x | 1000 kbit/s |
| Lowest rate | 1 Mbit/s | s x | 2.5 kbit/s |
| Retransmission timeout | 250 us | / s | 100 ms |
| Byte counter | 10 MB | same | 10 MB |
| Alpha gain g | 1/256 | same | 1/256 |
| Thresholds, buffers, messages, frames | bytes | same | bytes |

## Machine and versions

| What | Value |
| --- | --- |
| CPU | 11th Gen Intel(R) Core(TM) i7-11700K @ 3.60GHz |
| Logical CPUs | 8 |
| Memory, GiB | 11.7 |
| OS | Ubuntu 26.04.1 LTS |
| Kernel | 6.18.58.1-microsoft-standard-WSL2 |
| Docker | 29.10.2 |
| Containerlab | 0.83.0 |
| python | 3.14.11 |
| uv | 0.14.0 |
| gcc | 15.2.0 |
| tshark | 4.6.4 |
| Lab runs | 204, at commit 14e298b, 3f11d2f |
| Lab definition and agent code | 2295a1c2f4ed7a7b, 2e52502bf7f2b168 |

Images (images/images.lock):

```
quay.io/frrouting/frr:10.4.4 quay.io/frrouting/frr@sha256:a066f5b1489c198b599dd10613f463ecb4f7c6b93098b765a6bdb0ab0b4be983
python:3.14.11-slim-trixie python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
afb-switch:10.4.4-1 tc utility, iproute2-6.15.0, Python 3.12.13
afb-gpu:3.14.11-1 tc utility, iproute2-6.15.0, libbpf 1.5.0, Python 3.14.11
```

## Calibration

`make calibrate` (2026-12-24T13:57) looks for the fastest link rate at which the links are the bottleneck and the CPU is not. This machine holds 100 Mbit/s.

| Test | Passed | Measured [REAL] |
| --- | --- | --- |
| headroom | yes | 53710 frames/s unshaped, need >= 46211 |
| accuracy | yes | 99.99% of 100 Mbit/s delivered (window 98.5 to 100.5) |
| cpu | yes | sender 20% and sink 15% of one core (limit 50%) |
| linearity | yes | T(R/2)/T(R) = 2.001, T(R/4)/T(R) = 4.000 |
| fullload | yes | 8/8 sinks >= 97% of R (lowest 99.9%), host idle 32%, 0 socket drops, 0 NIC drops |

## Every run

`make rerun RUN=<id>` repeats a lab run. JCT is [REAL] clock time of [EMULATED] traffic.

| Run | JCT ratio [EMULATED] | JCT mean, ms [REAL] | JCT p50, ms [REAL] | JCT p95, ms [REAL] | JCT p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- |
| `ring-rail-s1-20261224T233829` | 1.001 | 621.2 | 620.9 | 622.4 | 623.3 |
| `ring-rail-s2-20261224T233937` | 1.001 | 621.0 | 620.7 | 621.9 | 623.1 |
| `ring-rail-s3-20261224T234046` | 1.001 | 621.2 | 620.8 | 623.0 | 626.1 |
| `ring-rail-s4-20261224T234155` | 1.001 | 621.2 | 621.0 | 622.8 | 624.2 |
| `ring-rail-s5-20261224T234303` | 1.002 | 621.6 | 621.4 | 623.0 | 624.4 |
| `ecmp-random-q1-s1-20261224T234412` | 2.000 | 1241.0 | 1241.0 | 1241.1 | 1241.2 |
| `ecmp-random-q1-s2-20261224T234453` | 1.997 | 1239.3 | 1241.0 | 1241.5 | 1242.8 |
| `ecmp-random-q1-s3-20261224T234534` | 2.000 | 1241.0 | 1241.0 | 1241.3 | 1241.4 |
| `ecmp-random-q1-s4-20261224T234615` | 1.997 | 1239.4 | 1241.0 | 1242.0 | 1243.8 |
| `ecmp-random-q1-s5-20261224T234655` | 1.997 | 1239.2 | 1241.0 | 1241.2 | 1241.6 |
| `ecmp-random-q1-s6-20261224T234736` | 2.000 | 1241.0 | 1241.0 | 1241.2 | 1241.2 |
| `ecmp-random-q1-s7-20261224T234817` | 2.999 | 1860.8 | 1865.3 | 1869.0 | 1870.4 |
| `ecmp-random-q1-s8-20261224T234916` | 1.997 | 1239.2 | 1240.9 | 1241.1 | 1241.9 |
| `ecmp-random-q1-s9-20261224T234957` | 1.997 | 1239.3 | 1240.9 | 1242.9 | 1244.3 |
| `ecmp-random-q1-s10-20261224T235038` | 1.997 | 1239.2 | 1240.9 | 1242.3 | 1242.5 |
| `ecmp-random-q1-s11-20261224T235119` | 2.000 | 1241.0 | 1241.0 | 1241.2 | 1241.3 |
| `ecmp-random-q1-s12-20261224T235200` | 2.000 | 1241.0 | 1241.0 | 1241.2 | 1241.2 |
| `ecmp-random-q1-s13-20261224T235240` | 2.998 | 1860.3 | 1862.5 | 1872.2 | 1872.5 |
| `ecmp-random-q1-s14-20261224T235340` | 2.998 | 1860.5 | 1861.8 | 1872.9 | 1873.4 |
| `ecmp-random-q1-s15-20261224T235439` | 1.997 | 1239.2 | 1241.0 | 1242.1 | 1243.1 |
| `ecmp-random-q1-s16-20261224T235520` | 2.998 | 1859.9 | 1867.4 | 1880.6 | 1881.3 |
| `ecmp-random-q1-s17-20261224T235620` | 2.000 | 1241.0 | 1241.0 | 1241.3 | 1241.7 |
| `ecmp-random-q1-s18-20261224T235700` | 1.997 | 1239.1 | 1241.0 | 1242.7 | 1244.9 |
| `ecmp-random-q1-s19-20261224T235741` | 1.997 | 1239.2 | 1240.9 | 1241.9 | 1243.2 |
| `ecmp-random-q1-s20-20261224T235822` | 1.997 | 1239.2 | 1241.0 | 1243.5 | 1243.7 |
| `ecmp-worst-s1-20261224T235903` | 4.000 | 2482.0 | 2482.0 | 2482.2 | 2482.4 |
| `ecmp-worst-s2-20261225T000021` | 4.000 | 2482.0 | 2482.0 | 2482.1 | 2482.4 |
| `ecmp-worst-s3-20261225T000139` | 4.000 | 2482.0 | 2481.9 | 2482.2 | 2482.2 |
| `ecmp-aware-s1-20261225T000257` | 1.001 | 621.2 | 620.8 | 623.3 | 623.4 |
| `ecmp-aware-s2-20261225T000320` | 1.003 | 622.1 | 621.4 | 626.3 | 627.1 |
| `ecmp-aware-s3-20261225T000342` | 1.002 | 621.8 | 621.2 | 623.8 | 625.1 |
| `ecmp-aware-s4-20261225T000404` | 1.002 | 621.9 | 621.4 | 624.5 | 625.3 |
| `ecmp-aware-s5-20261225T000426` | 1.002 | 621.9 | 621.3 | 624.7 | 625.2 |
| `ecmp-random-q2-s1-20261225T000448` | 1.996 | 1238.5 | 1203.0 | 1304.3 | 1304.7 |
| `ecmp-random-q2-s2-20261225T000529` | 2.000 | 1241.0 | 1243.9 | 1245.5 | 1246.8 |
| `ecmp-random-q2-s3-20261225T000610` | 1.996 | 1238.4 | 1203.3 | 1305.3 | 1305.6 |
| `ecmp-random-q2-s4-20261225T000650` | 1.996 | 1238.4 | 1204.0 | 1304.4 | 1304.9 |
| `ecmp-random-q2-s5-20261225T000731` | 1.996 | 1238.4 | 1230.8 | 1299.7 | 1299.8 |
| `ecmp-random-q2-s6-20261225T000812` | 1.499 | 930.0 | 924.7 | 963.5 | 965.2 |
| `ecmp-random-q2-s7-20261225T000844` | 2.000 | 1240.8 | 1239.5 | 1250.9 | 1253.2 |
| `ecmp-random-q2-s8-20261225T000924` | 1.996 | 1238.4 | 1203.5 | 1305.1 | 1305.2 |
| `ecmp-random-q2-s9-20261225T001005` | 2.500 | 1551.3 | 1551.9 | 1569.0 | 1582.5 |
| `ecmp-random-q2-s10-20261225T001055` | 1.500 | 930.8 | 930.8 | 931.3 | 931.4 |
| `ecmp-random-q4-s1-20261225T001127` | 1.750 | 1086.0 | 1086.0 | 1086.2 | 1086.3 |
| `ecmp-random-q4-s2-20261225T001203` | 1.750 | 1085.9 | 1082.8 | 1107.3 | 1119.6 |
| `ecmp-random-q4-s3-20261225T001239` | 1.499 | 930.2 | 930.1 | 950.8 | 952.8 |
| `ecmp-random-q4-s4-20261225T001311` | 1.500 | 930.9 | 931.0 | 936.5 | 938.5 |
| `ecmp-random-q4-s5-20261225T001342` | 1.746 | 1083.4 | 1055.2 | 1120.7 | 1122.3 |
| `ecmp-random-q4-s6-20261225T001419` | 1.500 | 930.8 | 931.0 | 935.7 | 936.5 |
| `ecmp-random-q4-s7-20261225T001450` | 1.500 | 930.8 | 930.6 | 943.1 | 944.9 |
| `ecmp-random-q4-s8-20261225T001522` | 1.500 | 930.8 | 928.6 | 959.2 | 959.7 |
| `ecmp-random-q4-s9-20261225T001553` | 1.499 | 930.1 | 928.4 | 946.8 | 948.0 |
| `ecmp-random-q4-s10-20261225T001625` | 1.249 | 775.1 | 769.4 | 802.2 | 807.3 |
| `ecmp-random-q8-s1-20261225T001652` | 1.499 | 930.5 | 930.5 | 948.2 | 951.9 |
| `ecmp-random-q8-s2-20261225T001723` | 1.375 | 853.4 | 853.4 | 853.7 | 858.3 |
| `ecmp-random-q8-s3-20261225T001753` | 1.250 | 775.8 | 775.9 | 776.7 | 776.8 |
| `ecmp-random-q8-s4-20261225T001820` | 1.125 | 698.0 | 697.9 | 700.1 | 700.2 |
| `ecmp-random-q8-s5-20261225T001844` | 1.376 | 853.7 | 853.5 | 853.6 | 859.2 |
| `ecmp-random-q8-s6-20261225T001913` | 1.125 | 698.2 | 698.3 | 699.2 | 699.7 |
| `ecmp-random-q8-s7-20261225T001938` | 1.375 | 853.4 | 853.3 | 853.8 | 853.8 |
| `ecmp-random-q8-s8-20261225T002007` | 1.624 | 1008.0 | 1009.2 | 1015.3 | 1017.8 |
| `ecmp-random-q8-s9-20261225T002041` | 1.250 | 775.8 | 775.8 | 776.6 | 776.7 |
| `ecmp-random-q8-s10-20261225T002108` | 1.623 | 1007.4 | 1008.0 | 1011.4 | 1011.8 |
| `ecmp-random-q16-s1-20261225T002142` | 1.313 | 814.8 | 814.8 | 815.2 | 815.4 |
| `ecmp-random-q16-s2-20261225T002211` | 1.437 | 892.0 | 892.4 | 897.7 | 899.7 |
| `ecmp-random-q16-s3-20261225T002241` | 1.188 | 737.2 | 737.2 | 737.5 | 737.7 |
| `ecmp-random-q16-s4-20261225T002307` | 1.250 | 776.0 | 776.0 | 776.5 | 776.8 |
| `ecmp-random-q16-s5-20261225T002335` | 1.250 | 776.1 | 776.0 | 776.3 | 776.6 |
| `ecmp-random-q16-s6-20261225T002402` | 1.625 | 1008.8 | 1008.9 | 1008.9 | 1009.1 |
| `ecmp-random-q16-s7-20261225T002436` | 1.062 | 659.6 | 659.7 | 662.0 | 662.4 |
| `ecmp-random-q16-s8-20261225T002500` | 1.125 | 698.4 | 698.4 | 698.7 | 698.8 |
| `ecmp-random-q16-s9-20261225T002525` | 1.313 | 814.9 | 814.8 | 815.2 | 816.4 |
| `ecmp-random-q16-s10-20261225T002620` | 1.250 | 776.2 | 776.0 | 776.6 | 778.5 |
| `ecmp-random-q1-paper-s1-20261225T002734` | 2.106 | 1306.5 | 1302.6 | 1380.7 | 1390.3 |
| `ecmp-random-q1-paper-s2-20261225T002818` | 2.083 | 1292.5 | 1292.8 | 1337.2 | 1341.3 |
| `ecmp-random-q1-paper-s3-20261225T002901` | 2.304 | 1429.5 | 1412.1 | 1577.0 | 1581.7 |
| `ecmp-random-q1-paper-s4-20261225T002948` | 2.148 | 1332.6 | 1311.8 | 1464.5 | 1475.5 |
| `ecmp-random-q1-paper-s5-20261225T003035` | 2.156 | 1337.5 | 1336.7 | 1508.3 | 1536.9 |
| `ecmp-random-q1-paper-s6-20261225T003120` | 2.101 | 1303.8 | 1307.5 | 1372.6 | 1394.9 |
| `ecmp-random-q1-paper-s7-20261225T003204` | 3.123 | 1938.0 | 1918.1 | 2118.8 | 2158.6 |
| `ecmp-random-q1-paper-s8-20261225T003308` | 2.144 | 1330.4 | 1347.8 | 1406.8 | 1440.6 |
| `ecmp-random-q1-paper-s9-20261225T003352` | 2.093 | 1299.0 | 1253.8 | 1540.4 | 1618.2 |
| `ecmp-random-q1-paper-s10-20261225T003437` | 2.033 | 1261.3 | 1258.3 | 1312.4 | 1319.0 |
| `ecmp-random-q1-paper-s11-20261225T003519` | 2.118 | 1314.4 | 1324.6 | 1370.7 | 1371.4 |
| `ecmp-random-q1-paper-s12-20261225T003604` | 2.071 | 1285.2 | 1269.1 | 1375.7 | 1381.8 |
| `ecmp-random-q1-paper-s13-20261225T003647` | 3.154 | 1957.3 | 1980.1 | 2079.6 | 2181.7 |
| `ecmp-random-q1-paper-s14-20261225T003751` | 3.143 | 1950.2 | 1951.6 | 2101.5 | 2179.0 |
| `ecmp-random-q1-paper-s15-20261225T003856` | 2.085 | 1293.5 | 1285.3 | 1375.6 | 1401.2 |
| `ecmp-random-q1-paper-s16-20261225T003940` | 3.159 | 1960.1 | 1956.1 | 2054.9 | 2182.3 |
| `ecmp-random-q1-paper-s17-20261225T004045` | 2.215 | 1374.5 | 1377.3 | 1479.5 | 1490.1 |
| `ecmp-random-q1-paper-s18-20261225T004132` | 2.066 | 1281.9 | 1269.6 | 1358.9 | 1387.3 |
| `ecmp-random-q1-paper-s19-20261225T004214` | 2.103 | 1305.0 | 1280.8 | 1495.4 | 1628.4 |
| `ecmp-random-q1-paper-s20-20261225T004258` | 2.051 | 1272.7 | 1263.9 | 1339.7 | 1343.3 |
| `ecmp-random-q1-tuned-s1-20261225T004340` | 2.065 | 1281.2 | 1280.0 | 1339.0 | 1369.1 |
| `ecmp-random-q1-tuned-s2-20261225T004422` | 2.059 | 1277.4 | 1273.1 | 1327.8 | 1399.8 |
| `ecmp-random-q1-tuned-s3-20261225T004504` | 2.056 | 1275.5 | 1274.1 | 1329.4 | 1336.5 |
| `ecmp-random-q1-tuned-s4-20261225T004545` | 2.056 | 1275.7 | 1262.7 | 1330.5 | 1388.1 |
| `ecmp-random-q1-tuned-s5-20261225T004627` | 2.049 | 1271.1 | 1274.9 | 1331.2 | 1346.6 |
| `ecmp-random-q1-tuned-s6-20261225T004709` | 2.051 | 1272.7 | 1277.5 | 1321.7 | 1325.8 |
| `ecmp-random-q1-tuned-s7-20261225T004751` | 3.080 | 1911.4 | 1920.7 | 1946.2 | 2004.0 |
| `ecmp-random-q1-tuned-s8-20261225T004852` | 2.043 | 1267.4 | 1267.3 | 1309.2 | 1319.3 |
| `ecmp-random-q1-tuned-s9-20261225T004934` | 2.064 | 1280.4 | 1269.7 | 1344.1 | 1352.5 |
| `ecmp-random-q1-tuned-s10-20261225T005016` | 2.053 | 1274.1 | 1275.1 | 1315.4 | 1331.5 |
| `ecmp-random-q1-tuned-s11-20261225T005057` | 2.076 | 1287.9 | 1284.3 | 1326.1 | 1376.0 |
| `ecmp-random-q1-tuned-s12-20261225T005139` | 2.046 | 1269.7 | 1272.0 | 1315.8 | 1319.5 |
| `ecmp-random-q1-tuned-s13-20261225T005221` | 3.090 | 1917.3 | 1905.2 | 1993.2 | 2026.5 |
| `ecmp-random-q1-tuned-s14-20261225T005322` | 3.103 | 1925.6 | 1925.7 | 1993.0 | 2004.4 |
| `ecmp-random-q1-tuned-s15-20261225T005424` | 2.041 | 1266.1 | 1266.7 | 1297.5 | 1309.3 |
| `ecmp-random-q1-tuned-s16-20261225T005505` | 3.085 | 1914.4 | 1910.8 | 1992.0 | 2004.0 |
| `ecmp-random-q1-tuned-s17-20261225T005606` | 2.062 | 1279.4 | 1270.0 | 1321.1 | 1375.2 |
| `ecmp-random-q1-tuned-s18-20261225T005648` | 2.046 | 1269.6 | 1265.4 | 1334.7 | 1343.4 |
| `ecmp-random-q1-tuned-s19-20261225T005730` | 2.045 | 1268.7 | 1257.8 | 1319.7 | 1357.5 |
| `ecmp-random-q1-tuned-s20-20261225T005811` | 2.048 | 1270.9 | 1269.4 | 1318.8 | 1322.3 |
| `a2a-1to1-random-s1-20261225T005853` | 1.042 | 277.5 | 277.4 | 280.6 | 283.0 |
| `a2a-1to1-random-s2-20261225T005905` | 1.045 | 278.5 | 277.5 | 285.5 | 286.7 |
| `a2a-1to1-random-s3-20261225T005917` | 1.042 | 277.5 | 276.4 | 282.5 | 283.5 |
| `a2a-1to1-random-s4-20261225T005928` | 1.045 | 278.5 | 278.7 | 282.5 | 284.9 |
| `a2a-1to1-random-s5-20261225T005940` | 1.042 | 277.5 | 277.5 | 281.3 | 284.1 |
| `a2a-2to1-random-s1-20261225T005952` | 1.999 | 532.5 | 532.5 | 532.7 | 532.7 |
| `a2a-2to1-random-s2-20261225T010012` | 1.999 | 532.5 | 532.5 | 532.7 | 532.8 |
| `a2a-2to1-random-s3-20261225T010032` | 1.998 | 532.2 | 532.2 | 532.4 | 532.5 |
| `a2a-2to1-random-s4-20261225T010052` | 1.333 | 355.2 | 355.2 | 355.7 | 355.8 |
| `a2a-2to1-random-s5-20261225T010106` | 1.666 | 443.9 | 443.9 | 444.2 | 444.2 |
| `a2a-2to1-aware-s1-20261225T010124` | 1.045 | 278.3 | 277.4 | 284.1 | 284.5 |
| `a2a-2to1-aware-s2-20261225T010136` | 1.043 | 277.8 | 277.0 | 282.4 | 284.6 |
| `a2a-2to1-aware-s3-20261225T010148` | 1.043 | 277.9 | 276.9 | 281.9 | 283.9 |
| `a2a-2to1-aware-s4-20261225T010200` | 1.042 | 277.7 | 277.9 | 281.4 | 282.9 |
| `a2a-2to1-aware-s5-20261225T010212` | 1.044 | 278.0 | 277.4 | 282.2 | 284.8 |
| `dcqcn-check-2to1-s1-20261225T011054` | accounting only |  |  |  |  |
| `incast2-nocc-s1-20261224T181238` | 2.422 | 1100.9 | 1122.1 | 1454.0 | 1604.1 |
| `incast2-nocc-s2-20261224T181342` | 2.606 | 1184.7 | 1218.0 | 1470.8 | 1515.1 |
| `incast2-nocc-s3-20261224T181451` | 2.551 | 1159.6 | 1170.0 | 1556.0 | 1821.3 |
| `incast2-nocc-deep-s1-20261224T181558` | 1.002 | 455.3 | 455.3 | 455.4 | 455.5 |
| `incast2-nocc-deep-s2-20261224T181626` | 1.002 | 455.3 | 455.2 | 455.4 | 455.6 |
| `incast2-nocc-deep-s3-20261224T181654` | 1.001 | 455.2 | 455.2 | 455.4 | 455.6 |
| `incast2-late-s1-20261224T181723` | 1.038 | 471.7 | 455.2 | 577.5 | 661.1 |
| `incast2-late-s2-20261224T181756` | 1.038 | 471.7 | 455.2 | 577.5 | 661.1 |
| `incast2-late-s3-20261224T181828` | 1.038 | 471.7 | 455.2 | 577.6 | 661.2 |
| `incast2-paper-s1-20261224T181901` | 1.066 | 484.5 | 479.4 | 541.9 | 560.5 |
| `incast2-paper-s2-20261224T181932` | 1.048 | 476.5 | 465.1 | 517.2 | 529.4 |
| `incast2-paper-s3-20261224T182002` | 1.089 | 494.8 | 488.6 | 551.6 | 609.4 |
| `incast2-tuned-s1-20261224T182035` | 1.081 | 491.3 | 490.9 | 504.4 | 513.6 |
| `incast2-tuned-s2-20261224T182105` | 1.075 | 488.5 | 488.8 | 501.1 | 515.8 |
| `incast2-tuned-s3-20261224T182135` | 1.076 | 489.3 | 490.9 | 502.6 | 506.1 |
| `incast2-admission-s1-20261224T182206` | 1.033 | 469.5 | 469.0 | 475.4 | 483.3 |
| `incast2-admission-s2-20261224T182235` | 1.035 | 470.6 | 470.7 | 476.6 | 478.5 |
| `incast2-admission-s3-20261224T182304` | 1.033 | 469.4 | 469.1 | 475.0 | 477.7 |
| `incast4-nocc-s1-20261224T200806` | above 67 | did not finish |  |  |  |
| `incast4-nocc-s2-20261224T201339` | above 40 | did not finish |  |  |  |
| `incast4-nocc-s3-20261224T201913` | above 34 | did not finish |  |  |  |
| `incast4-nocc-deep-s1-20261224T184014` | 1.001 | 809.9 | 809.8 | 810.2 | 810.8 |
| `incast4-nocc-deep-s2-20261224T184102` | 1.092 | 883.7 | 826.9 | 1233.2 | 1233.3 |
| `incast4-nocc-deep-s3-20261224T184154` | 1.092 | 883.8 | 826.9 | 1233.2 | 1233.5 |
| `incast4-late-s1-20261224T184246` | 1.162 | 940.1 | 886.6 | 1107.8 | 1304.2 |
| `incast4-late-s2-20261224T184343` | 1.154 | 933.8 | 890.4 | 1140.3 | 1204.5 |
| `incast4-late-s3-20261224T184440` | 1.159 | 937.9 | 884.1 | 1106.5 | 1199.2 |
| `incast4-paper-s1-20261224T180737` | 1.078 | 872.3 | 862.2 | 944.0 | 998.3 |
| `incast4-paper-s2-20261224T184537` | 1.105 | 893.7 | 880.5 | 975.8 | 1088.0 |
| `incast4-paper-s3-20261224T184632` | 1.090 | 882.3 | 878.6 | 959.7 | 996.1 |
| `incast4-paper-8m-s1-20261224T195354` | 1.077 | 3162.9 | 3138.0 | 3361.5 | 3407.1 |
| `incast4-paper-8m-s2-20261224T195654` | 1.092 | 3206.4 | 3177.3 | 3418.2 | 3504.7 |
| `incast4-paper-8m-s3-20261224T195956` | 1.094 | 3213.6 | 3182.3 | 3487.3 | 3583.9 |
| `incast4-tuned-s1-20261224T184726` | 1.095 | 885.6 | 884.1 | 909.7 | 918.6 |
| `incast4-tuned-s2-20261224T184818` | 1.093 | 884.6 | 880.8 | 909.2 | 917.9 |
| `incast4-tuned-s3-20261224T184910` | 1.095 | 886.3 | 884.5 | 905.7 | 934.8 |
| `incast4-admission-s1-20261224T180648` | 1.024 | 828.2 | 827.7 | 838.3 | 841.7 |
| `incast4-admission-s2-20261224T185002` | 1.022 | 826.9 | 826.7 | 834.5 | 838.2 |
| `incast4-admission-s3-20261224T185051` | 1.024 | 828.2 | 828.7 | 836.5 | 838.8 |
| `incast7-nocc-s1-20261224T202614` | above 187 | did not finish |  |  |  |
| `incast7-nocc-s2-20261224T203029` | above 187 | did not finish |  |  |  |
| `incast7-nocc-s3-20261224T190838` | above 187 | did not finish |  |  |  |
| `incast7-nocc-deep-s1-20261224T191708` | 1.307 | 1752.5 | 1735.6 | 1833.7 | 1843.5 |
| `incast7-nocc-deep-s2-20261224T191847` | 1.298 | 1740.8 | 1735.4 | 1832.4 | 1842.8 |
| `incast7-nocc-deep-s3-20261224T192027` | 1.993 | 2672.7 | 2558.3 | 3012.1 | 3107.3 |
| `incast7-late-s1-20261224T180830` | 1.215 | 1629.1 | 1669.9 | 1859.5 | 1932.8 |
| `incast7-late-s2-20261224T192257` | 1.228 | 1646.7 | 1697.9 | 1809.7 | 1820.3 |
| `incast7-late-s3-20261224T192434` | 1.222 | 1638.2 | 1687.0 | 1805.6 | 1864.2 |
| `incast7-paper-s1-20261224T192610` | 1.139 | 1527.5 | 1517.6 | 1632.3 | 1663.3 |
| `incast7-paper-s2-20261224T192739` | 1.144 | 1533.7 | 1522.4 | 1682.0 | 1729.8 |
| `incast7-paper-s3-20261224T192908` | 1.171 | 1570.3 | 1550.1 | 1704.3 | 1748.3 |
| `incast7-tuned-s1-20261224T193455` | 1.215 | 1629.0 | 1629.9 | 1662.1 | 1663.8 |
| `incast7-tuned-s2-20261224T193628` | 1.225 | 1642.2 | 1638.6 | 1679.0 | 1704.5 |
| `incast7-tuned-s3-20261224T193802` | 1.225 | 1642.2 | 1639.9 | 1671.5 | 1681.1 |
| `incast7-admission-s1-20261224T193936` | 1.001 | 1342.4 | 1342.4 | 1342.6 | 1342.6 |
| `incast7-admission-s2-20261224T194053` | 1.001 | 1342.4 | 1342.4 | 1342.7 | 1342.8 |
| `incast7-admission-s3-20261224T194210` | 1.001 | 1342.4 | 1342.4 | 1342.6 | 1342.7 |
| `sweep-kmin-5000-s1-20261224T194328` | 1.104 | 893.1 | 884.3 | 995.8 | 1034.0 |
| `sweep-kmin-5000-s2-20261224T194422` | 1.108 | 896.1 | 875.4 | 987.5 | 1047.0 |
| `sweep-kmin-5000-s3-20261224T194517` | 1.096 | 886.5 | 877.6 | 962.9 | 995.8 |
| `sweep-kmin-100000-s1-20261224T194612` | 1.114 | 901.7 | 891.3 | 981.7 | 1043.7 |
| `sweep-kmin-100000-s2-20261224T194707` | 1.071 | 866.9 | 861.2 | 919.5 | 934.2 |
| `sweep-kmin-100000-s3-20261224T194800` | 1.066 | 862.3 | 858.0 | 905.9 | 915.2 |
| `sweep-kmin-1000000-s1-20261224T194853` | 1.007 | 814.7 | 809.8 | 842.2 | 846.2 |
| `sweep-kmin-1000000-s2-20261224T194945` | 1.027 | 830.9 | 823.9 | 878.2 | 898.4 |
| `sweep-kmin-1000000-s3-20261224T195037` | 1.024 | 828.9 | 810.4 | 899.8 | 912.2 |
| `sweep-kmin-5000000-s1-20261224T195129` | 1.001 | 809.8 | 809.8 | 810.1 | 810.4 |
| `sweep-kmin-5000000-s2-20261224T195217` | 1.001 | 809.8 | 809.8 | 810.0 | 810.5 |
| `sweep-kmin-5000000-s3-20261224T195305` | 1.001 | 809.8 | 809.8 | 810.2 | 810.4 |
| `converge-paper-s1-20261225T011105` |  |  |  |  |  |
| `converge-paper-s2-20261225T011117` |  |  |  |  |  |
| `converge-paper-s3-20261225T011128` |  |  |  |  |  |
| `converge-tuned-s1-20261225T011140` |  |  |  |  |  |
| `converge-tuned-s2-20261225T011151` |  |  |  |  |  |
| `converge-tuned-s3-20261225T011203` |  |  |  |  |  |

| Run | Repeats | JCT ratio [SIMULATED] |
| --- | --- | --- |
| `sim-xval-ecmp-random-q1-s1-20261225T010223` | `ecmp-random-q1-s1-20261224T234412` | 2.000 |
| `sim-xval-ecmp-random-q1-s2-20261225T010223` | `ecmp-random-q1-s2-20261224T234453` | 1.997 |
| `sim-xval-ecmp-random-q1-s3-20261225T010224` | `ecmp-random-q1-s3-20261224T234534` | 2.000 |
| `sim-xval-ecmp-random-q1-s4-20261225T010224` | `ecmp-random-q1-s4-20261224T234615` | 1.997 |
| `sim-xval-ecmp-random-q1-s5-20261225T010224` | `ecmp-random-q1-s5-20261224T234655` | 1.997 |
| `sim-xval-incast4-nocc-s1-20261225T010225` | `incast4-nocc-s1-20261224T200806` | above 101 |
| `sim-xval-incast4-nocc-s2-20261225T010225` | `incast4-nocc-s2-20261224T201339` | above 40 |
| `sim-xval-incast4-nocc-s3-20261225T010226` | `incast4-nocc-s3-20261224T201913` | above 40 |
| `sim-xval-incast4-paper-s1-20261225T010227` | `incast4-paper-s1-20261224T180737` | 1.109 |
| `sim-xval-incast4-paper-s2-20261225T010227` | `incast4-paper-s2-20261224T184537` | 1.127 |
| `sim-xval-incast4-paper-s3-20261225T010227` | `incast4-paper-s3-20261224T184632` | 1.111 |
| `sim-xval-incast4-tuned-s1-20261225T010227` | `incast4-tuned-s1-20261224T184726` | 1.103 |
| `sim-xval-incast4-tuned-s2-20261225T010227` | `incast4-tuned-s2-20261224T184818` | 1.103 |
| `sim-xval-incast4-tuned-s3-20261225T010227` | `incast4-tuned-s3-20261224T184910` | 1.102 |
| `sim-pfc-incast2-nodcqcn-s1-20261224T233600` | `incast2-nocc-s1-20261224T181238` | 1.001 |
| `sim-pfc-incast2-nodcqcn-s2-20261224T233600` | `incast2-nocc-s2-20261224T181342` | 1.001 |
| `sim-pfc-incast2-nodcqcn-s3-20261224T233600` | `incast2-nocc-s3-20261224T181451` | 1.001 |
| `sim-pfc-incast2-paper-s1-20261224T233600` | `incast2-paper-s1-20261224T181901` | 1.034 |
| `sim-pfc-incast2-paper-s2-20261224T233600` | `incast2-paper-s2-20261224T181932` | 1.021 |
| `sim-pfc-incast2-paper-s3-20261224T233600` | `incast2-paper-s3-20261224T182002` | 1.025 |
| `sim-pfc-incast2-tuned-s1-20261224T233600` | `incast2-tuned-s1-20261224T182035` | 1.043 |
| `sim-pfc-incast2-tuned-s2-20261224T233600` | `incast2-tuned-s2-20261224T182105` | 1.044 |
| `sim-pfc-incast2-tuned-s3-20261224T233600` | `incast2-tuned-s3-20261224T182135` | 1.051 |
| `sim-pfc-incast4-nodcqcn-s1-20261224T233601` | `incast4-nocc-s1-20261224T200806` | 1.000 |
| `sim-pfc-incast4-nodcqcn-s2-20261224T233601` | `incast4-nocc-s2-20261224T201339` | 1.000 |
| `sim-pfc-incast4-nodcqcn-s3-20261224T233601` | `incast4-nocc-s3-20261224T201913` | 1.000 |
| `sim-pfc-incast4-paper-s1-20261224T233601` | `incast4-paper-s1-20261224T180737` | 1.056 |
| `sim-pfc-incast4-paper-s2-20261224T233601` | `incast4-paper-s2-20261224T184537` | 1.046 |
| `sim-pfc-incast4-paper-s3-20261224T233601` | `incast4-paper-s3-20261224T184632` | 1.058 |
| `sim-pfc-incast4-tuned-s1-20261224T233601` | `incast4-tuned-s1-20261224T184726` | 1.063 |
| `sim-pfc-incast4-tuned-s2-20261224T233601` | `incast4-tuned-s2-20261224T184818` | 1.064 |
| `sim-pfc-incast4-tuned-s3-20261224T233602` | `incast4-tuned-s3-20261224T184910` | 1.065 |
| `sim-pfc-incast7-nodcqcn-s1-20261224T233602` | `incast7-nocc-s1-20261224T202614` | 1.000 |
| `sim-pfc-incast7-nodcqcn-s2-20261224T233602` | `incast7-nocc-s2-20261224T203029` | 1.000 |
| `sim-pfc-incast7-nodcqcn-s3-20261224T233602` | `incast7-nocc-s3-20261224T190838` | 1.000 |
| `sim-pfc-incast7-paper-s1-20261224T233602` | `incast7-paper-s1-20261224T192610` | 1.012 |
| `sim-pfc-incast7-paper-s2-20261224T233602` | `incast7-paper-s2-20261224T192739` | 1.002 |
| `sim-pfc-incast7-paper-s3-20261224T233603` | `incast7-paper-s3-20261224T192908` | 1.009 |
| `sim-pfc-incast7-tuned-s1-20261224T233603` | `incast7-tuned-s1-20261224T193455` | 1.018 |
| `sim-pfc-incast7-tuned-s2-20261224T233603` | `incast7-tuned-s2-20261224T193628` | 1.018 |
| `sim-pfc-incast7-tuned-s3-20261224T233603` | `incast7-tuned-s3-20261224T193802` | 1.018 |
| `sim-victim-s1-20261224T233604` | nothing |  |
| `sim-star-2-s1-20261224T233604` | nothing |  |
| `sim-star-4-s1-20261224T233604` | nothing |  |
| `sim-star-8-s1-20261224T233604` | nothing |  |
| `sim-star-16-s1-20261224T233604` | nothing |  |
| `sim-star-32-s1-20261224T233604` | nothing |  |
| `sim-star-64-s1-20261224T233604` | nothing |  |
