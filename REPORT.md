# AI-Fabric-Bench report

`make report` writes this file from 262 files `runs/<id>/run.json`. Do not edit it.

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
| Same, sprayed, ordered receiver | 1.05 [EMULATED] | 0 [EMULATED] |
| Same, sprayed, unordered receiver | 1.01 [EMULATED] | 0 [EMULATED] |
| Incast 4:1, no congestion control | did not finish, above 40 [EMULATED] | 4513196 [EMULATED] |
| Incast 4:1, DCQCN that marks late | 1.15 [EMULATED] | 4991 [EMULATED] |
| Incast 4:1, DCQCN as published | 1.11 [EMULATED] | 0 [EMULATED] |
| Incast 4:1, DCQCN tuned | 1.09 [EMULATED] | 2 [EMULATED] |
| Incast 4:1, receiver hands out credits | 1.02 [EMULATED] | 0 [EMULATED] |
| Incast 7:1 with PFC | 1.00 [SIMULATED] | 0 [SIMULATED] |
| Bystander of a 5:1 incast with PFC (50% is fair) | gets 18% of the line rate [SIMULATED] | 0 [SIMULATED] |

## Read this before quoting a number

- The draft asks for 100 iterations. The baseline measures 100, ECMP runs 25 (a run's paths are fixed, so the spread is across seeds) and incast runs 50. Each discards 5 warm-up iterations first.
- The JCT ratio has compute time on both sides, as the draft defines it. For incast that hides part of the slowdown, so the tables also give the ratio without it.
- Round trips do not scale. 8 us on a 40 Gbit/s fabric would be 3.2 ms here, but a marked packet leads to a rate cut after 0.10 ms [EMULATED]. With a CNP every 20 ms that makes the DCQCN loop 13% faster than a scaled real one.
- Linux RED spaces its marks out, a switch ASIC tosses a coin per packet.
- The retransmission timeout is the scaled 250 us, or the time a full queue needs to drain where that is longer (`nocc-deep`, the Kmin sweep). With the short one, senders resend packets that are only waiting, until the deep queue overflows too.
- The ring's roofline has no ACKs on the data links, because in both rings a GPU that sends over the fabric receives over NVLink.
- Nothing here says how fast real RDMA hardware is.

## Baseline: ring AllReduce along the rails

Neighbours in this ring are on the same leaf or in the same server, so no data crosses a spine and nothing can collide. It is the ring at its best.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ring-rail | 1 to 5 | 1.000 (exact) | 1.002 | 0.000 | 0.03% | 1.001 to 1.002 | 1.001 | 1.005 | 1.008 |

- Slowest single iteration: 1.011 x the roofline [EMULATED]
- Bus bandwidth: 94.48 Mbit/s, 94.5% of the line rate and 99.8% of what headers leave of it [EMULATED]
- Data packets lost 0 [EMULATED], ECN marks 0 [REAL], retransmits 0 [EMULATED]

## ECMP collisions

This ring visits the GPUs in rank order, which sends four of its eight flows across the spines, all from leaf1. Linux picks a spine per flow by hashing addresses and ports. Two flows on one uplink take twice as long, and every other rank waits for them.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ecmp-random-q1 | 1 to 20 | 2.125 (exact, all outcomes) | 2.198 | 0.410 | 18.66% (above 5%) | 2.048 to 2.398 | 2.000 | 3.014 | 3.024 |
| ecmp-worst | 1 to 3 | 4.000 (exact) | 4.000 | 0.000 | 0.00% | 4.000 to 4.000 | 4.000 | 4.000 | 4.000 |
| ecmp-aware | 1 to 5 | 1.000 (exact) | 1.003 | 0.001 | 0.05% | 1.003 to 1.004 | 1.003 | 1.006 | 1.010 |
| ecmp-random-q2 | 1 to 10 | 1.775 (Monte Carlo, 1000 draws) | 1.948 | 0.284 | 14.56% (above 5%) | 1.797 to 2.099 | 1.995 | 2.500 | 2.500 |
| ecmp-random-q4 | 1 to 10 | 1.542 (Monte Carlo, 1000 draws) | 1.549 | 0.158 | 10.17% (above 5%) | 1.450 to 1.649 | 1.500 | 1.794 | 1.805 |
| ecmp-random-q8 | 1 to 10 | 1.381 (Monte Carlo, 1000 draws) | 1.363 | 0.181 | 13.30% (above 5%) | 1.262 to 1.475 | 1.375 | 1.627 | 1.645 |
| ecmp-random-q16 | 1 to 10 | 1.263 (Monte Carlo, 1000 draws) | 1.281 | 0.159 | 12.43% (above 5%) | 1.194 to 1.381 | 1.250 | 1.625 | 1.629 |
| ecmp-random-q1-paper | 1 to 20 | none | 2.345 | 0.426 | 18.17% (above 5%) | 2.174 to 2.535 | 2.140 | 3.233 | 3.451 |
| ecmp-random-q1-tuned | 1 to 20 | none | 2.265 | 0.429 | 18.96% (above 5%) | 2.106 to 2.472 | 2.069 | 3.159 | 3.233 |
| a2a-1to1-random | 1 to 5 | 1.023 (Monte Carlo, 1000 draws) | 1.042 | 0.002 | 0.20% | 1.040 to 1.043 | 1.041 | 1.057 | 1.062 |
| a2a-2to1-random | 1 to 5 | 1.786 (Monte Carlo, 1000 draws) | 1.799 | 0.297 | 16.53% (above 5%) | 1.533 to 1.999 | 1.998 | 1.999 | 2.000 |
| a2a-2to1-aware | 1 to 5 | 1.000 (exact) | 1.041 | 0.002 | 0.23% | 1.039 to 1.042 | 1.039 | 1.056 | 1.070 |

CV above 5%: ecmp-random-q1, ecmp-random-q2, ecmp-random-q4, ecmp-random-q8, ecmp-random-q16, ecmp-random-q1-paper, ecmp-random-q1-tuned, a2a-2to1-random (every seed draws other paths, so compare each run with its own prediction).

Before each run, probes find the spine of every source port. The fluid model turns those paths into a prediction for that very run. MMR (busiest uplink over the mean) and JFI (Jain's fairness) come from the byte counters of the uplinks.

| Scenario | Predicted for the paths taken [SIMULATED] | JCT ratio [EMULATED] | Uplink MMR [REAL] | Uplink JFI [REAL] | Bus bandwidth over line rate [EMULATED] | Data lost [EMULATED] | Largest queue, KB [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ecmp-random-q1 | 2.200 | 2.198 | 2.200 | 0.580 | 44.2% | 0 | 3595 |
| ecmp-worst | 4.000 | 4.000 | 4.000 | 0.250 | 23.7% | 0 | 3598 |
| ecmp-aware | 1.000 | 1.003 | 1.000 | 1.000 | 94.3% | 0 | 2 |
| ecmp-random-q2 | 1.950 | 1.948 | 1.950 | 0.702 | 49.6% | 0 | 2330 |
| ecmp-random-q4 | 1.550 | 1.549 | 1.550 | 0.847 | 61.7% | 0 | 1662 |
| ecmp-random-q8 | 1.363 | 1.363 | 1.363 | 0.911 | 70.6% | 0 | 1156 |
| ecmp-random-q16 | 1.281 | 1.281 | 1.281 | 0.955 | 74.8% | 0 | 1023 |
| ecmp-random-q1-paper | 2.200 | 2.345 | 2.200 | 0.580 | 41.4% | 0 | 624 |
| ecmp-random-q1-tuned | 2.200 | 2.265 | 2.200 | 0.580 | 42.9% | 0 | 129 |
| a2a-1to1-random | 1.000 | 1.042 | 1.633 | 0.808 | 105.8% | 0 | 3 |
| a2a-2to1-random | 1.800 | 1.799 | 1.633 | 0.808 | 62.8% | 0 | 3278 |
| a2a-2to1-aware | 1.000 | 1.041 | 1.000 | 1.000 | 105.9% | 0 | 3 |

Largest gap between a run and its own prediction, over 83 runs without congestion control: 4.5% [EMULATED]

![JCT ratio by queue pairs per flow](docs/img/ecmp_by_q.png)

![Measured against predicted ratio, per run](docs/img/ecmp_fluid.png)

## Congestion control under incast

N senders write 2 MiB each to gpu00 at the same moment, then compute for 100 ms and do it again. The profiles: `nocc` sends at line rate into a 1 MB buffer, `nocc-deep` into 6 MB, `late` is DCQCN with marking from 75% of the buffer, `paper` is DCQCN with the published settings, `tuned` reacts and recovers faster, and `admission` adds credits handed out by the receiver.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| incast2-nocc | 1 to 3 | none | 2.529 | 0.039 | 1.55% | 2.486 to 2.563 | 2.488 | 3.475 | 3.838 |
| incast2-nocc-deep | 1 to 3 | none | 1.001 | 0.000 | 0.00% | 1.001 to 1.001 | 1.001 | 1.002 | 1.002 |
| incast2-late | 1 to 3 | none | 1.038 | 0.000 | 0.01% | 1.038 to 1.038 | 1.001 | 1.304 | 1.512 |
| incast2-paper | 1 to 3 | 2.900 (prototype) | 1.078 | 0.048 | 4.43% | 1.043 to 1.132 | 1.066 | 1.186 | 1.318 |
| incast2-tuned | 1 to 3 | 1.150 (prototype) | 1.077 | 0.001 | 0.12% | 1.076 to 1.078 | 1.076 | 1.107 | 1.120 |
| incast2-admission | 1 to 3 | none | 1.033 | 0.001 | 0.07% | 1.032 to 1.034 | 1.033 | 1.047 | 1.052 |
| incast4-nocc | 1 to 3 | none | above 40 | did not finish | none | none | none | none | none |
| incast4-nocc-deep | 1 to 3 | none | 1.085 | 0.073 | 6.75% (above 5%) | 1.001 to 1.132 | 1.022 | 1.524 | 1.524 |
| incast4-late | 1 to 3 | none | 1.155 | 0.005 | 0.42% | 1.150 to 1.159 | 1.120 | 1.352 | 1.431 |
| incast4-paper | 1 to 3 | 3.800 (prototype) | 1.113 | 0.032 | 2.86% | 1.091 to 1.150 | 1.101 | 1.227 | 1.280 |
| incast4-paper-8m | 1 to 3 | none | 1.084 | 0.003 | 0.27% | 1.081 to 1.087 | 1.077 | 1.167 | 1.207 |
| incast4-tuned | 1 to 3 | 1.150 (prototype) | 1.090 | 0.002 | 0.20% | 1.088 to 1.093 | 1.089 | 1.113 | 1.125 |
| incast4-admission | 1 to 3 | none | 1.023 | 0.002 | 0.15% | 1.022 to 1.025 | 1.023 | 1.035 | 1.038 |
| incast7-nocc | 1 to 3 | none | above 187 | did not finish | none | none | none | none | none |
| incast7-nocc-deep | 1 to 3 | none | 1.524 | 0.388 | 25.49% (above 5%) | 1.295 to 1.973 | 1.294 | 2.106 | 2.378 |
| incast7-late | 1 to 3 | none | 1.220 | 0.010 | 0.81% | 1.213 to 1.232 | 1.258 | 1.361 | 1.413 |
| incast7-paper | 1 to 3 | 2.400 (prototype) | 1.141 | 0.008 | 0.74% | 1.135 to 1.150 | 1.140 | 1.217 | 1.249 |
| incast7-tuned | 1 to 3 | none | 1.221 | 0.005 | 0.44% | 1.216 to 1.227 | 1.220 | 1.241 | 1.266 |
| incast7-admission | 1 to 3 | none | 1.001 | 0.000 | 0.01% | 1.001 to 1.001 | 1.001 | 1.001 | 1.002 |
| sweep-kmin-5000 | 1 to 3 | none | 1.089 | 0.007 | 0.64% | 1.081 to 1.093 | 1.074 | 1.185 | 1.277 |
| sweep-kmin-100000 | 1 to 3 | none | 1.107 | 0.028 | 2.52% | 1.085 to 1.138 | 1.096 | 1.207 | 1.294 |
| sweep-kmin-1000000 | 1 to 3 | none | 1.019 | 0.004 | 0.35% | 1.015 to 1.023 | 1.001 | 1.080 | 1.111 |
| sweep-kmin-5000000 | 1 to 3 | none | 1.001 | 0.000 | 0.00% | 1.001 to 1.001 | 1.001 | 1.001 | 1.001 |

CV above 5%: incast4-nocc-deep, incast7-nocc-deep (cause not isolated).

`dcqcn-check-2to1` has no ratio because it only checks the accounting. In its run the switch marked 346 packets [REAL] and the receiver counted 346 [EMULATED].

The predictions marked prototype come from a Python model written before the lab existed.

Without an end: `incast4-nocc`, `incast7-nocc`. The receiver sends one NAK per missing packet. When the resent packet is dropped as well, only the timeout helps, and four senders at line rate drop most of what they resend. Each of these runs was cut off at three times its ideal duration plus 30 s. Their ratio is a lower bound, and they are in no other mean. Packets that still waited in a queue at that moment count as lost.

The published DCQCN settings did not over-react here, although the prototype said they would: 4:1 takes 1.11 [EMULATED] times the ideal time, and 1.08 [EMULATED] with 8 MiB per sender. Only the first iteration is slow, 3.56 [EMULATED]. A queue pair starts with alpha = 1, and what it has learned by then stays with it for the rest of the run.

The tuned settings were meant to lose nothing up to 4:1. At 4:1 they lost 5 of 1352244 data packets in 3 runs [EMULATED].

Counts below are means per run. Queue depth is sampled every 20 ms, so the peak is a lower bound. Lost data is what the agents sent minus what arrived. One-way delay is arrival minus the send time inside the packet. The first iteration belongs to the warm-up and is in no mean: its queue pairs are new, so DCQCN still has alpha = 1 and halves the rate at every CNP. The ratio of that column leaves compute time out.

### Incast 2:1

| Profile | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nocc | 2.53 | 2.96 | 3.66 | 350609 | 790064 | 735 | 384 | 0 | 0 | 1000 | 1000 | 80.5 | 80.9 |
| nocc-deep | 1.00 | 1.00 | 1.00 | 0 | 0 | 0 | 0 | 0 | 0 | 2187 | 2214 | 89.2 | 176.1 |
| late | 1.04 | 1.05 | 4.89 | 634 | 1533 | 2 | 0 | 2487 | 140 | 921 | 1000 | 23.2 | 74.9 |
| paper | 1.08 | 1.10 | 1.55 | 0 | 0 | 0 | 0 | 428 | 254 | 39 | 207 | 1.4 | 3.5 |
| tuned | 1.08 | 1.10 | 1.10 | 0 | 0 | 0 | 0 | 63761 | 4146 | 197 | 262 | 0.7 | 16.5 |
| admission | 1.03 | 1.04 | 1.07 | 0 | 0 | 0 | 0 | 30829 | 4061 | 52 | 53 | 1.0 | 4.7 |

### Incast 4:1

| Profile | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nocc | above 40 | above 45 | did not finish | 4513196 | 6353338 | 2542 | 5096 | 0 | 0 | 1000 | 1000 | 80.6 | 107.5 |
| nocc-deep | 1.09 | 1.10 | 1.21 | 21930 | 29279 | 139 | 8 | 0 | 0 | 5477 | 5477 | 232.0 | 496.7 |
| late | 1.15 | 1.18 | 3.94 | 4991 | 30893 | 111 | 38 | 38812 | 776 | 999 | 1000 | 4.7 | 80.2 |
| paper | 1.11 | 1.13 | 3.56 | 0 | 10 | 0 | 10 | 2977 | 1115 | 126 | 890 | 2.0 | 10.7 |
| tuned | 1.09 | 1.10 | 1.09 | 2 | 188 | 1 | 0 | 188785 | 21234 | 748 | 967 | 2.9 | 61.6 |
| admission | 1.02 | 1.03 | 1.03 | 0 | 0 | 0 | 0 | 81452 | 19131 | 52 | 53 | 2.0 | 4.7 |

### Incast 7:1

| Profile | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nocc | above 187 | above 202 | did not finish | 15844843 | 18733163 | 3123 | 15837 | 0 | 0 | 1000 | 1000 | 133.8 | 161.4 |
| nocc-deep | 1.52 | 1.57 | 1.51 | 351892 | 804744 | 793 | 72 | 0 | 0 | 6000 | 6000 | 412.9 | 705.9 |
| late | 1.22 | 1.24 | 2.51 | 15283 | 88676 | 477 | 213 | 107099 | 3255 | 1000 | 1000 | 12.4 | 80.2 |
| paper | 1.14 | 1.15 | 2.34 | 1077 | 2021 | 7 | 27 | 46558 | 3537 | 249 | 999 | 1.6 | 20.5 |
| tuned | 1.22 | 1.24 | 1.17 | 60111 | 170040 | 625 | 355 | 607528 | 80938 | 1000 | 1000 | 5.1 | 86.9 |
| admission | 1.00 | 1.00 | 1.00 | 0 | 0 | 0 | 0 | 275853 | 49056 | 52 | 53 | 4.1 | 4.7 |

### Incast 4:1, paper timers, 12 MB buffer, by marking threshold

| Kmin | JCT ratio [EMULATED] | Without compute time [EMULATED] | First iteration [EMULATED] | Data lost [EMULATED] | Resent [EMULATED] | NAKs [EMULATED] | RTOs [EMULATED] | ECN marks [REAL] | CNPs [EMULATED] | Queue p99, KB [REAL] | Queue peak, KB [REAL] | Delay p50, ms [REAL] | Delay p99, ms [REAL] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 KB | 1.09 | 1.10 | 3.55 | 0 | 0 | 0 | 0 | 2872 | 1104 | 117 | 892 | 2.2 | 10.0 |
| 100 KB | 1.11 | 1.12 | 3.62 | 0 | 0 | 0 | 0 | 5170 | 1018 | 193 | 1044 | 7.7 | 16.0 |
| 1000 KB | 1.02 | 1.02 | 2.59 | 0 | 1 | 0 | 1 | 6940 | 920 | 1934 | 5614 | 71.5 | 233.5 |
| 5000 KB | 1.00 | 1.00 | 1.00 | 0 | 0 | 0 | 0 | 218 | 185 | 5795 | 5886 | 259.5 | 523.1 |

The 6 MB queue of `nocc-deep` takes 480 ms to drain when it is full.

![Incast ratio by profile](docs/img/incast_ratio.png)

![Queue depth and one-way delay at 4:1](docs/img/incast_cdf.png)

### Fairness

Two long flows share the way into gpu00, then two more join.

| Scenario | Watched for, s | Time to within 10% of a fair share, s, by seed [EMULATED] |
| --- | --- | --- |
| converge-paper | 5 | never, 3.8, never |
| converge-tuned | 5 | 1.6, 3.4, 0.7 |

## Packet spraying

The same ring, but every packet takes the next spine, so the uplinks fill evenly whatever the hash does. Packets then overtake each other. RoCEv2 reads that as loss, so its receiver throws away everything behind the gap. `spray-rud` keeps those packets and asks only for one that is still missing after 5 ms. That receiver is inspired by Ultra Ethernet. It is not RoCEv2, and it is not UET either.

| Scenario | Seeds | Predicted ratio [SIMULATED] | JCT ratio, mean [EMULATED] | SD [EMULATED] | CV [EMULATED] | 95% CI [EMULATED] | p50 [EMULATED] | p95 [EMULATED] | p99 [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| spray-gbn | 1 to 5 | 1.000 (exact) | 1.049 | 0.004 | 0.39% | 1.046 to 1.052 | 1.044 | 1.097 | 1.111 |
| spray-rud | 1 to 5 | 1.000 (exact) | 1.013 | 0.002 | 0.17% | 1.012 to 1.014 | 1.012 | 1.022 | 1.030 |

All paths here are equally long, so packets only change places when one queue is longer than another. A packet counts as out of order if one sent before it is still missing.

| Scenario | Receiver | JCT ratio [EMULATED] | Uplink MMR [REAL] | Out of order, packets/s [EMULATED] | NAKs [EMULATED] | Resent [EMULATED] | Data lost [EMULATED] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ecmp-aware | ordered, one path per flow | 1.003 | 1.000 | 0 | 0 | 0 | 0 |
| spray-gbn | ordered (Go-Back-N) | 1.049 | 1.000 | 1450 | 3600 | 33491 | 0 |
| spray-rud | unordered | 1.013 | 1.000 | 221 | 0 | 0 | 0 |

## What PFC would have done

Linux veth links have no PAUSE frames, so PFC exists only in the simulator (`sim/src`). It reproduces a pause timeline calculated by hand to the picosecond (`make sim-test`), and with PFC off it has to agree with the lab first:

| Lab scenario | Seed | JCT ratio in the lab [EMULATED] | JCT ratio [SIMULATED] | Gap [SIMULATED] |
| --- | --- | --- | --- | --- |
| ecmp-random-q1 | 1 | 2.000 | 2.000 | +0.0% |
| ecmp-random-q1 | 2 | 1.997 | 1.997 | -0.0% |
| ecmp-random-q1 | 3 | 2.000 | 2.000 | -0.0% |
| ecmp-random-q1 | 4 | 1.997 | 1.997 | -0.0% |
| ecmp-random-q1 | 5 | 1.997 | 1.997 | -0.0% |
| incast4-nocc | 1 | above 51 | above 67 | neither finished |
| incast4-nocc | 2 | above 29 | above 40 | neither finished |
| incast4-nocc | 3 | above 40 | above 34 | neither finished |
| incast4-paper | 1 | 1.091 | 1.086 | -0.4% |
| incast4-paper | 2 | 1.150 | 1.117 | -2.9% |
| incast4-paper | 3 | 1.099 | 1.089 | -0.9% |
| incast4-tuned | 1 | 1.093 | 1.103 | +1.0% |
| incast4-tuned | 2 | 1.088 | 1.103 | +1.4% |
| incast4-tuned | 3 | 1.091 | 1.106 | +1.4% |

With PFC on, a port asks for a pause at 20 KB of stored input and lets go at 10 KB:

| Scenario | JCT ratio [SIMULATED] | Drops [SIMULATED] | PAUSE frames per run [SIMULATED] | Most paused port [SIMULATED] |
| --- | --- | --- | --- | --- |
| sim-pfc-incast2-nodcqcn | 1.001 | 0 | 22000 | 40% of the time |
| sim-pfc-incast2-paper | 1.017 | 0 | 10601 | 29% of the time |
| sim-pfc-incast2-tuned | 1.045 | 0 | 8951 | 18% of the time |
| sim-pfc-incast4-nodcqcn | 1.000 | 0 | 40993 | 66% of the time |
| sim-pfc-incast4-paper | 1.051 | 0 | 23124 | 45% of the time |
| sim-pfc-incast4-tuned | 1.065 | 0 | 32620 | 46% of the time |
| sim-pfc-incast7-nodcqcn | 1.000 | 0 | 76886 | 79% of the time |
| sim-pfc-incast7-paper | 1.008 | 0 | 79037 | 74% of the time |
| sim-pfc-incast7-tuned | 1.017 | 0 | 62849 | 61% of the time |

The victim: gpu01 sends to gpu30, which nobody else uses, over the spine that gpu11's incast flow also takes. Half of the line rate would be fair.

| DCQCN | PFC | Victim, share of line rate [SIMULATED] | Incast, share of line rate [SIMULATED] | Drops [SIMULATED] | PAUSE frames [SIMULATED] |
| --- | --- | --- | --- | --- | --- |
| none | on | 18% | 100% | 0 | 2746 |
| none | off | 4% | 100% | 112747 | 0 |
| tuned | on | 63% | 97% | 0 | 876 |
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

- `ecmp-random-q1-paper-s1-20261225T022925`: rank 7 loop lag 6.9 ms, limit 5 [REAL]
- `ecmp-random-q8-s9-20261225T022319`: rank 0 loop lag 7.6 ms, limit 5 (and 6 like it) [REAL]

Earlier versions of the code produced 103, not listed here.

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
| Lab runs | 214, at commit 4c376c6 |
| Lab definition and agent code | 2295a1c2f4ed7a7b, 254c690492f238e3 |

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
| `ring-rail-s1-20261225T014258` | 1.001 | 621.3 | 620.9 | 623.1 | 625.4 |
| `ring-rail-s2-20261225T014407` | 1.001 | 621.3 | 620.8 | 623.1 | 623.7 |
| `ring-rail-s3-20261225T014515` | 1.002 | 621.6 | 621.3 | 623.3 | 624.6 |
| `ring-rail-s4-20261225T014624` | 1.002 | 621.7 | 621.5 | 623.1 | 624.2 |
| `ring-rail-s5-20261225T014733` | 1.002 | 621.6 | 621.2 | 623.8 | 624.8 |
| `ecmp-random-q1-s1-20261225T014841` | 2.000 | 1241.0 | 1241.0 | 1241.4 | 1241.5 |
| `ecmp-random-q1-s2-20261225T014922` | 1.997 | 1239.2 | 1241.0 | 1241.5 | 1241.8 |
| `ecmp-random-q1-s3-20261225T015003` | 2.000 | 1241.0 | 1241.0 | 1241.1 | 1241.1 |
| `ecmp-random-q1-s4-20261225T015044` | 1.997 | 1239.2 | 1240.9 | 1242.4 | 1243.5 |
| `ecmp-random-q1-s5-20261225T015124` | 1.997 | 1239.2 | 1241.0 | 1241.4 | 1241.5 |
| `ecmp-random-q1-s6-20261225T015205` | 2.000 | 1241.0 | 1241.0 | 1241.2 | 1241.2 |
| `ecmp-random-q1-s7-20261225T015246` | 2.996 | 1859.0 | 1860.6 | 1875.2 | 1875.9 |
| `ecmp-random-q1-s8-20261225T015345` | 1.997 | 1239.2 | 1240.9 | 1241.2 | 1241.5 |
| `ecmp-random-q1-s9-20261225T015426` | 1.997 | 1239.2 | 1241.0 | 1241.5 | 1241.9 |
| `ecmp-random-q1-s10-20261225T015507` | 1.997 | 1239.2 | 1240.9 | 1241.9 | 1244.4 |
| `ecmp-random-q1-s11-20261225T015548` | 2.000 | 1241.0 | 1241.0 | 1241.0 | 1241.1 |
| `ecmp-random-q1-s12-20261225T015628` | 2.000 | 1241.0 | 1241.0 | 1241.1 | 1241.2 |
| `ecmp-random-q1-s13-20261225T015709` | 2.999 | 1860.6 | 1860.5 | 1878.9 | 1879.3 |
| `ecmp-random-q1-s14-20261225T015809` | 2.998 | 1860.0 | 1868.1 | 1872.7 | 1873.1 |
| `ecmp-random-q1-s15-20261225T015908` | 1.997 | 1239.2 | 1241.0 | 1241.2 | 1241.2 |
| `ecmp-random-q1-s16-20261225T015949` | 2.998 | 1859.9 | 1866.5 | 1870.5 | 1872.2 |
| `ecmp-random-q1-s17-20261225T020048` | 2.000 | 1241.0 | 1241.0 | 1241.1 | 1241.1 |
| `ecmp-random-q1-s18-20261225T020129` | 1.997 | 1239.2 | 1241.0 | 1241.2 | 1242.5 |
| `ecmp-random-q1-s19-20261225T020210` | 1.997 | 1239.2 | 1241.0 | 1241.6 | 1242.1 |
| `ecmp-random-q1-s20-20261225T020250` | 1.997 | 1239.2 | 1240.9 | 1243.4 | 1244.4 |
| `ecmp-worst-s1-20261225T020331` | 4.000 | 2482.0 | 2482.0 | 2482.1 | 2482.2 |
| `ecmp-worst-s2-20261225T020450` | 4.000 | 2482.0 | 2481.9 | 2482.1 | 2482.3 |
| `ecmp-worst-s3-20261225T020608` | 4.000 | 2482.0 | 2482.0 | 2482.1 | 2482.1 |
| `ecmp-aware-s1-20261225T013852` | 1.004 | 622.7 | 622.3 | 626.4 | 626.8 |
| `ecmp-aware-s2-20261225T013914` | 1.003 | 622.0 | 622.1 | 624.2 | 624.5 |
| `ecmp-aware-s3-20261225T013936` | 1.003 | 622.5 | 622.5 | 623.6 | 623.7 |
| `ecmp-aware-s4-20261225T013958` | 1.004 | 622.9 | 623.1 | 624.2 | 624.4 |
| `ecmp-aware-s5-20261225T014020` | 1.003 | 622.4 | 622.2 | 624.0 | 625.1 |
| `ecmp-random-q2-s1-20261225T020726` | 1.996 | 1238.4 | 1203.3 | 1305.0 | 1305.2 |
| `ecmp-random-q2-s2-20261225T020807` | 2.000 | 1241.0 | 1241.5 | 1243.5 | 1244.3 |
| `ecmp-random-q2-s3-20261225T020847` | 1.996 | 1238.4 | 1202.1 | 1304.2 | 1304.4 |
| `ecmp-random-q2-s4-20261225T020928` | 1.996 | 1238.5 | 1203.6 | 1304.6 | 1304.7 |
| `ecmp-random-q2-s5-20261225T021009` | 1.995 | 1238.1 | 1213.6 | 1291.4 | 1291.8 |
| `ecmp-random-q2-s6-20261225T021050` | 1.499 | 930.1 | 925.0 | 969.1 | 970.5 |
| `ecmp-random-q2-s7-20261225T021121` | 2.000 | 1240.8 | 1239.5 | 1252.5 | 1254.0 |
| `ecmp-random-q2-s8-20261225T021202` | 1.996 | 1238.4 | 1203.9 | 1304.1 | 1305.2 |
| `ecmp-random-q2-s9-20261225T021243` | 2.500 | 1551.3 | 1551.3 | 1551.4 | 1551.5 |
| `ecmp-random-q2-s10-20261225T021333` | 1.500 | 930.8 | 930.8 | 930.9 | 930.9 |
| `ecmp-random-q4-s1-20261225T021405` | 1.750 | 1085.9 | 1086.3 | 1100.2 | 1103.6 |
| `ecmp-random-q4-s2-20261225T021441` | 1.749 | 1085.5 | 1082.8 | 1108.6 | 1115.6 |
| `ecmp-random-q4-s3-20261225T021517` | 1.499 | 930.1 | 929.7 | 953.7 | 956.2 |
| `ecmp-random-q4-s4-20261225T021548` | 1.500 | 930.9 | 930.9 | 935.5 | 937.1 |
| `ecmp-random-q4-s5-20261225T021620` | 1.746 | 1083.3 | 1053.1 | 1120.1 | 1121.7 |
| `ecmp-random-q4-s6-20261225T021656` | 1.500 | 930.8 | 930.7 | 932.0 | 932.3 |
| `ecmp-random-q4-s7-20261225T021728` | 1.500 | 930.8 | 930.8 | 932.6 | 932.7 |
| `ecmp-random-q4-s8-20261225T021759` | 1.500 | 930.8 | 924.3 | 958.9 | 961.1 |
| `ecmp-random-q4-s9-20261225T021831` | 1.499 | 930.3 | 929.1 | 945.1 | 949.3 |
| `ecmp-random-q4-s10-20261225T021902` | 1.249 | 775.3 | 768.3 | 806.1 | 808.4 |
| `ecmp-random-q8-s1-20261225T021929` | 1.500 | 931.0 | 931.4 | 945.1 | 947.2 |
| `ecmp-random-q8-s2-20261225T022001` | 1.376 | 853.7 | 853.4 | 853.8 | 859.9 |
| `ecmp-random-q8-s3-20261225T022030` | 1.250 | 775.8 | 775.8 | 776.5 | 776.5 |
| `ecmp-random-q8-s4-20261225T022057` | 1.125 | 698.1 | 698.2 | 702.5 | 704.3 |
| `ecmp-random-q8-s5-20261225T022122` | 1.375 | 853.4 | 853.4 | 853.7 | 853.7 |
| `ecmp-random-q8-s6-20261225T022151` | 1.125 | 698.2 | 698.2 | 699.2 | 699.6 |
| `ecmp-random-q8-s7-20261225T022215` | 1.375 | 853.4 | 853.4 | 853.7 | 853.8 |
| `ecmp-random-q8-s8-20261225T022245` | 1.625 | 1008.5 | 1008.4 | 1010.5 | 1010.7 |
| `ecmp-random-q8-s9-20261225T022346` | 1.250 | 775.9 | 775.9 | 777.0 | 777.5 |
| `ecmp-random-q8-s10-20261225T022413` | 1.625 | 1008.5 | 1008.7 | 1023.8 | 1024.9 |
| `ecmp-random-q16-s1-20261225T022447` | 1.312 | 814.8 | 814.8 | 815.2 | 815.3 |
| `ecmp-random-q16-s2-20261225T022516` | 1.437 | 892.0 | 890.9 | 897.4 | 897.7 |
| `ecmp-random-q16-s3-20261225T022546` | 1.187 | 737.2 | 737.2 | 737.6 | 737.6 |
| `ecmp-random-q16-s4-20261225T022612` | 1.250 | 776.0 | 776.0 | 776.6 | 776.6 |
| `ecmp-random-q16-s5-20261225T022639` | 1.250 | 776.0 | 776.0 | 776.3 | 776.4 |
| `ecmp-random-q16-s6-20261225T022707` | 1.625 | 1008.8 | 1008.7 | 1012.8 | 1019.6 |
| `ecmp-random-q16-s7-20261225T022741` | 1.062 | 659.6 | 659.6 | 661.9 | 663.6 |
| `ecmp-random-q16-s8-20261225T022805` | 1.125 | 698.4 | 698.4 | 698.7 | 698.9 |
| `ecmp-random-q16-s9-20261225T022830` | 1.313 | 814.8 | 814.8 | 815.1 | 815.3 |
| `ecmp-random-q16-s10-20261225T022858` | 1.250 | 776.0 | 776.0 | 776.5 | 776.5 |
| `ecmp-random-q1-paper-s1-20261225T023013` | 2.297 | 1425.1 | 1404.9 | 1622.9 | 1683.0 |
| `ecmp-random-q1-paper-s2-20261225T023100` | 2.065 | 1281.1 | 1273.4 | 1341.0 | 1366.9 |
| `ecmp-random-q1-paper-s3-20261225T023143` | 2.114 | 1311.6 | 1288.2 | 1421.1 | 1432.2 |
| `ecmp-random-q1-paper-s4-20261225T023226` | 2.093 | 1298.4 | 1301.0 | 1373.8 | 1379.7 |
| `ecmp-random-q1-paper-s5-20261225T023310` | 2.339 | 1451.5 | 1444.4 | 1579.1 | 1591.9 |
| `ecmp-random-q1-paper-s6-20261225T023357` | 2.056 | 1275.6 | 1271.4 | 1359.0 | 1404.7 |
| `ecmp-random-q1-paper-s7-20261225T023440` | 3.111 | 1930.1 | 1900.6 | 2157.5 | 2191.9 |
| `ecmp-random-q1-paper-s8-20261225T023545` | 2.143 | 1329.7 | 1336.6 | 1461.9 | 1468.4 |
| `ecmp-random-q1-paper-s9-20261225T023630` | 2.043 | 1267.9 | 1268.7 | 1327.7 | 1336.0 |
| `ecmp-random-q1-paper-s10-20261225T023713` | 2.222 | 1378.9 | 1386.9 | 1536.7 | 1539.9 |
| `ecmp-random-q1-paper-s11-20261225T023759` | 2.089 | 1296.1 | 1273.7 | 1390.2 | 1434.3 |
| `ecmp-random-q1-paper-s12-20261225T023843` | 2.052 | 1273.4 | 1258.9 | 1330.1 | 1364.3 |
| `ecmp-random-q1-paper-s13-20261225T023925` | 3.197 | 1983.6 | 1993.2 | 2164.5 | 2257.2 |
| `ecmp-random-q1-paper-s14-20261225T024030` | 3.082 | 1912.3 | 1916.6 | 2012.9 | 2054.7 |
| `ecmp-random-q1-paper-s15-20261225T024133` | 2.554 | 1584.8 | 1566.0 | 1765.6 | 1811.7 |
| `ecmp-random-q1-paper-s16-20261225T024224` | 3.164 | 1963.1 | 1942.0 | 2094.2 | 2168.8 |
| `ecmp-random-q1-paper-s17-20261225T024329` | 2.050 | 1272.0 | 1259.5 | 1334.4 | 1339.4 |
| `ecmp-random-q1-paper-s18-20261225T024412` | 2.111 | 1309.7 | 1300.8 | 1474.3 | 1482.3 |
| `ecmp-random-q1-paper-s19-20261225T024456` | 2.072 | 1285.5 | 1276.5 | 1389.2 | 1437.3 |
| `ecmp-random-q1-paper-s20-20261225T024540` | 2.055 | 1274.9 | 1287.0 | 1323.2 | 1329.5 |
| `ecmp-random-q1-tuned-s1-20261225T024623` | 2.090 | 1297.1 | 1297.0 | 1347.8 | 1352.1 |
| `ecmp-random-q1-tuned-s2-20261225T024705` | 2.051 | 1272.4 | 1268.9 | 1346.2 | 1358.4 |
| `ecmp-random-q1-tuned-s3-20261225T024747` | 2.065 | 1281.6 | 1278.4 | 1321.0 | 1347.5 |
| `ecmp-random-q1-tuned-s4-20261225T024829` | 2.043 | 1267.6 | 1265.0 | 1326.3 | 1332.6 |
| `ecmp-random-q1-tuned-s5-20261225T024910` | 2.047 | 1269.8 | 1267.9 | 1314.0 | 1325.8 |
| `ecmp-random-q1-tuned-s6-20261225T024952` | 2.044 | 1268.5 | 1275.6 | 1315.7 | 1332.1 |
| `ecmp-random-q1-tuned-s7-20261225T025034` | 3.104 | 1926.0 | 1931.6 | 1992.0 | 2013.3 |
| `ecmp-random-q1-tuned-s8-20261225T025135` | 2.048 | 1270.7 | 1265.2 | 1314.9 | 1342.1 |
| `ecmp-random-q1-tuned-s9-20261225T025217` | 2.046 | 1269.3 | 1269.4 | 1301.3 | 1314.2 |
| `ecmp-random-q1-tuned-s10-20261225T025259` | 2.052 | 1273.4 | 1271.0 | 1327.6 | 1366.2 |
| `ecmp-random-q1-tuned-s11-20261225T025340` | 2.073 | 1286.5 | 1280.0 | 1367.6 | 1373.0 |
| `ecmp-random-q1-tuned-s12-20261225T025423` | 2.049 | 1271.2 | 1265.3 | 1321.6 | 1332.2 |
| `ecmp-random-q1-tuned-s13-20261225T025504` | 3.106 | 1927.1 | 1931.5 | 2002.2 | 2021.0 |
| `ecmp-random-q1-tuned-s14-20261225T025606` | 3.103 | 1925.2 | 1915.0 | 2028.8 | 2051.3 |
| `ecmp-random-q1-tuned-s15-20261225T025707` | 2.050 | 1271.9 | 1275.6 | 1322.3 | 1342.2 |
| `ecmp-random-q1-tuned-s16-20261225T025749` | 3.095 | 1920.5 | 1929.9 | 1980.4 | 2002.6 |
| `ecmp-random-q1-tuned-s17-20261225T025850` | 2.056 | 1275.5 | 1281.3 | 1307.4 | 1310.0 |
| `ecmp-random-q1-tuned-s18-20261225T025932` | 2.049 | 1271.1 | 1269.1 | 1327.5 | 1339.4 |
| `ecmp-random-q1-tuned-s19-20261225T030013` | 2.085 | 1293.5 | 1299.1 | 1399.5 | 1412.6 |
| `ecmp-random-q1-tuned-s20-20261225T030056` | 2.048 | 1271.0 | 1272.6 | 1317.6 | 1326.3 |
| `a2a-1to1-random-s1-20261225T030137` | 1.039 | 276.8 | 276.8 | 279.0 | 279.8 |
| `a2a-1to1-random-s2-20261225T030149` | 1.042 | 277.5 | 277.3 | 282.3 | 282.8 |
| `a2a-1to1-random-s3-20261225T030201` | 1.042 | 277.7 | 277.4 | 281.5 | 283.7 |
| `a2a-1to1-random-s4-20261225T030213` | 1.041 | 277.2 | 277.1 | 280.3 | 280.7 |
| `a2a-1to1-random-s5-20261225T030224` | 1.045 | 278.3 | 278.0 | 282.8 | 283.0 |
| `a2a-2to1-random-s1-20261225T030236` | 1.999 | 532.5 | 532.5 | 532.7 | 532.8 |
| `a2a-2to1-random-s2-20261225T030256` | 1.999 | 532.5 | 532.5 | 532.7 | 532.7 |
| `a2a-2to1-random-s3-20261225T030316` | 1.998 | 532.2 | 532.2 | 532.5 | 532.5 |
| `a2a-2to1-random-s4-20261225T030336` | 1.333 | 355.2 | 355.2 | 356.0 | 356.1 |
| `a2a-2to1-random-s5-20261225T030350` | 1.666 | 443.9 | 443.9 | 444.0 | 444.1 |
| `a2a-2to1-aware-s1-20261225T030407` | 1.040 | 277.1 | 276.3 | 280.1 | 284.1 |
| `a2a-2to1-aware-s2-20261225T030419` | 1.043 | 277.8 | 277.5 | 280.3 | 281.9 |
| `a2a-2to1-aware-s3-20261225T030431` | 1.038 | 276.5 | 276.8 | 279.8 | 280.0 |
| `a2a-2to1-aware-s4-20261225T030443` | 1.039 | 276.7 | 276.1 | 281.2 | 283.5 |
| `a2a-2to1-aware-s5-20261225T030455` | 1.044 | 278.0 | 277.7 | 282.0 | 284.6 |
| `dcqcn-check-2to1-s1-20261225T030507` | accounting only |  |  |  |  |
| `incast2-nocc-s1-20261225T030520` | 2.486 | 1130.0 | 1125.0 | 1582.9 | 1783.8 |
| `incast2-nocc-s2-20261225T030625` | 2.539 | 1154.2 | 1139.3 | 1559.9 | 1605.4 |
| `incast2-nocc-s3-20261225T030732` | 2.563 | 1164.8 | 1157.1 | 1571.1 | 1699.0 |
| `incast2-nocc-deep-s1-20261225T030840` | 1.001 | 455.2 | 455.2 | 455.3 | 455.3 |
| `incast2-nocc-deep-s2-20261225T030908` | 1.001 | 455.2 | 455.2 | 455.3 | 455.3 |
| `incast2-nocc-deep-s3-20261225T030937` | 1.001 | 455.2 | 455.2 | 455.3 | 455.3 |
| `incast2-late-s1-20261225T031005` | 1.038 | 471.8 | 455.2 | 577.6 | 661.4 |
| `incast2-late-s2-20261225T031038` | 1.038 | 471.7 | 455.2 | 577.5 | 661.2 |
| `incast2-late-s3-20261225T031111` | 1.038 | 471.7 | 455.2 | 577.6 | 661.0 |
| `incast2-paper-s1-20261225T031144` | 1.043 | 474.3 | 471.7 | 498.0 | 528.2 |
| `incast2-paper-s2-20261225T031214` | 1.132 | 514.6 | 512.8 | 573.0 | 620.0 |
| `incast2-paper-s3-20261225T031247` | 1.057 | 480.5 | 481.3 | 506.6 | 510.9 |
| `incast2-tuned-s1-20261225T031317` | 1.078 | 489.9 | 490.5 | 503.0 | 506.3 |
| `incast2-tuned-s2-20261225T031347` | 1.076 | 488.9 | 488.5 | 502.9 | 505.3 |
| `incast2-tuned-s3-20261225T031417` | 1.078 | 490.0 | 488.9 | 501.9 | 511.1 |
| `incast2-admission-s1-20261225T031447` | 1.034 | 469.9 | 469.5 | 476.2 | 477.7 |
| `incast2-admission-s2-20261225T031516` | 1.032 | 469.3 | 469.6 | 476.6 | 479.4 |
| `incast2-admission-s3-20261225T031545` | 1.034 | 469.8 | 469.7 | 475.2 | 476.5 |
| `incast4-nocc-s1-20261225T031615` | above 51 | did not finish |  |  |  |
| `incast4-nocc-s2-20261225T031902` | above 29 | did not finish |  |  |  |
| `incast4-nocc-s3-20261225T032149` | above 40 | did not finish |  |  |  |
| `incast4-nocc-deep-s1-20261225T032436` | 1.001 | 809.7 | 809.7 | 809.8 | 809.9 |
| `incast4-nocc-deep-s2-20261225T032524` | 1.132 | 916.2 | 826.9 | 1233.3 | 1233.4 |
| `incast4-nocc-deep-s3-20261225T032619` | 1.122 | 908.1 | 826.9 | 1233.3 | 1233.5 |
| `incast4-late-s1-20261225T032713` | 1.156 | 935.6 | 918.4 | 1103.4 | 1130.7 |
| `incast4-late-s2-20261225T032810` | 1.159 | 937.8 | 887.5 | 1129.0 | 1157.5 |
| `incast4-late-s3-20261225T032907` | 1.150 | 930.1 | 897.3 | 1073.1 | 1209.8 |
| `incast4-paper-s1-20261225T033004` | 1.091 | 882.7 | 872.9 | 991.0 | 999.0 |
| `incast4-paper-s2-20261225T033058` | 1.150 | 930.1 | 926.6 | 1018.7 | 1072.4 |
| `incast4-paper-s3-20261225T033154` | 1.099 | 888.8 | 886.8 | 952.0 | 993.9 |
| `incast4-paper-8m-s1-20261225T033249` | 1.081 | 3175.3 | 3158.1 | 3405.2 | 3550.1 |
| `incast4-paper-8m-s2-20261225T033549` | 1.087 | 3192.6 | 3164.9 | 3454.0 | 3539.7 |
| `incast4-paper-8m-s3-20261225T033851` | 1.085 | 3185.3 | 3158.6 | 3425.1 | 3451.0 |
| `incast4-tuned-s1-20261225T034152` | 1.093 | 884.0 | 882.3 | 901.4 | 909.3 |
| `incast4-tuned-s2-20261225T034244` | 1.088 | 880.5 | 879.8 | 900.1 | 902.2 |
| `incast4-tuned-s3-20261225T034336` | 1.091 | 882.3 | 882.1 | 899.5 | 929.1 |
| `incast4-admission-s1-20261225T034428` | 1.022 | 826.8 | 826.5 | 835.1 | 838.1 |
| `incast4-admission-s2-20261225T034517` | 1.023 | 828.1 | 827.7 | 838.0 | 839.1 |
| `incast4-admission-s3-20261225T034605` | 1.025 | 829.3 | 828.8 | 838.3 | 842.2 |
| `incast7-nocc-s1-20261225T034655` | above 187 | did not finish |  |  |  |
| `incast7-nocc-s2-20261225T035109` | above 187 | did not finish |  |  |  |
| `incast7-nocc-s3-20261225T035524` | above 187 | did not finish |  |  |  |
| `incast7-nocc-deep-s1-20261225T035939` | 1.305 | 1750.3 | 1735.4 | 1842.3 | 1851.1 |
| `incast7-nocc-deep-s2-20261225T040120` | 1.295 | 1735.9 | 1733.0 | 1822.9 | 1834.2 |
| `incast7-nocc-deep-s3-20261225T040259` | 1.973 | 2645.3 | 2556.4 | 3057.9 | 3590.2 |
| `incast7-late-s1-20261225T040531` | 1.213 | 1626.8 | 1696.8 | 1782.9 | 1797.7 |
| `incast7-late-s2-20261225T040706` | 1.232 | 1651.4 | 1692.1 | 1842.9 | 1880.7 |
| `incast7-late-s3-20261225T040842` | 1.216 | 1630.4 | 1674.2 | 1832.7 | 1894.3 |
| `incast7-paper-s1-20261225T041017` | 1.137 | 1524.2 | 1521.0 | 1621.3 | 1624.5 |
| `incast7-paper-s2-20261225T041146` | 1.150 | 1542.7 | 1530.0 | 1660.3 | 1705.5 |
| `incast7-paper-s3-20261225T041315` | 1.135 | 1522.1 | 1531.7 | 1608.7 | 1644.9 |
| `incast7-tuned-s1-20261225T041444` | 1.220 | 1635.7 | 1635.9 | 1658.8 | 1660.0 |
| `incast7-tuned-s2-20261225T041618` | 1.216 | 1631.2 | 1632.1 | 1658.8 | 1668.0 |
| `incast7-tuned-s3-20261225T041751` | 1.227 | 1645.2 | 1641.9 | 1690.7 | 1712.6 |
| `incast7-admission-s1-20261225T041925` | 1.001 | 1342.4 | 1342.4 | 1342.6 | 1342.6 |
| `incast7-admission-s2-20261225T042043` | 1.001 | 1342.3 | 1342.3 | 1342.6 | 1342.8 |
| `incast7-admission-s3-20261225T042200` | 1.001 | 1342.5 | 1342.4 | 1342.7 | 1343.2 |
| `sweep-kmin-5000-s1-20261225T042317` | 1.092 | 883.9 | 863.3 | 994.4 | 1074.0 |
| `sweep-kmin-5000-s2-20261225T042411` | 1.081 | 874.5 | 865.2 | 946.4 | 962.6 |
| `sweep-kmin-5000-s3-20261225T042505` | 1.093 | 884.7 | 882.1 | 956.7 | 973.9 |
| `sweep-kmin-100000-s1-20261225T042559` | 1.098 | 888.5 | 882.7 | 944.2 | 984.7 |
| `sweep-kmin-100000-s2-20261225T042654` | 1.085 | 877.9 | 872.9 | 937.6 | 971.9 |
| `sweep-kmin-100000-s3-20261225T042748` | 1.138 | 921.1 | 917.8 | 1015.8 | 1083.4 |
| `sweep-kmin-1000000-s1-20261225T042844` | 1.015 | 821.6 | 810.3 | 860.7 | 899.1 |
| `sweep-kmin-1000000-s2-20261225T042936` | 1.023 | 827.4 | 809.9 | 876.7 | 935.8 |
| `sweep-kmin-1000000-s3-20261225T043028` | 1.019 | 824.7 | 811.2 | 874.0 | 889.4 |
| `sweep-kmin-5000000-s1-20261225T043121` | 1.001 | 809.8 | 809.8 | 809.9 | 810.0 |
| `sweep-kmin-5000000-s2-20261225T043209` | 1.001 | 809.7 | 809.7 | 809.9 | 810.3 |
| `sweep-kmin-5000000-s3-20261225T043258` | 1.001 | 809.8 | 809.7 | 809.9 | 810.4 |
| `converge-paper-s1-20261225T043346` |  |  |  |  |  |
| `converge-paper-s2-20261225T043358` |  |  |  |  |  |
| `converge-paper-s3-20261225T043409` |  |  |  |  |  |
| `converge-tuned-s1-20261225T043420` |  |  |  |  |  |
| `converge-tuned-s2-20261225T043432` |  |  |  |  |  |
| `converge-tuned-s3-20261225T043443` |  |  |  |  |  |
| `spray-gbn-s1-20261225T013505` | 1.050 | 651.5 | 648.5 | 678.9 | 687.2 |
| `spray-gbn-s2-20261225T013528` | 1.043 | 647.1 | 645.1 | 667.4 | 671.0 |
| `spray-gbn-s3-20261225T013551` | 1.050 | 651.5 | 647.4 | 679.6 | 694.8 |
| `spray-gbn-s4-20261225T013614` | 1.050 | 651.7 | 651.7 | 674.3 | 685.4 |
| `spray-gbn-s5-20261225T013637` | 1.054 | 654.0 | 649.8 | 682.4 | 686.6 |
| `spray-rud-s1-20261225T013700` | 1.012 | 628.0 | 627.2 | 632.0 | 632.6 |
| `spray-rud-s2-20261225T013722` | 1.012 | 628.1 | 627.9 | 632.5 | 634.0 |
| `spray-rud-s3-20261225T013745` | 1.015 | 629.5 | 629.9 | 635.2 | 637.9 |
| `spray-rud-s4-20261225T013807` | 1.011 | 627.5 | 627.3 | 630.3 | 632.0 |
| `spray-rud-s5-20261225T013829` | 1.015 | 629.9 | 629.3 | 637.9 | 639.3 |

| Run | Repeats | JCT ratio [SIMULATED] |
| --- | --- | --- |
| `sim-xval-ecmp-random-q1-s1-20261225T043454` | `ecmp-random-q1-s1-20261225T014841` | 2.000 |
| `sim-xval-ecmp-random-q1-s2-20261225T043454` | `ecmp-random-q1-s2-20261225T014922` | 1.997 |
| `sim-xval-ecmp-random-q1-s3-20261225T043454` | `ecmp-random-q1-s3-20261225T015003` | 2.000 |
| `sim-xval-ecmp-random-q1-s4-20261225T043455` | `ecmp-random-q1-s4-20261225T015044` | 1.997 |
| `sim-xval-ecmp-random-q1-s5-20261225T043455` | `ecmp-random-q1-s5-20261225T015124` | 1.997 |
| `sim-xval-incast4-nocc-s1-20261225T043455` | `incast4-nocc-s1-20261225T031615` | above 67 |
| `sim-xval-incast4-nocc-s2-20261225T043456` | `incast4-nocc-s2-20261225T031902` | above 40 |
| `sim-xval-incast4-nocc-s3-20261225T043457` | `incast4-nocc-s3-20261225T032149` | above 34 |
| `sim-xval-incast4-paper-s1-20261225T043458` | `incast4-paper-s1-20261225T033004` | 1.086 |
| `sim-xval-incast4-paper-s2-20261225T043458` | `incast4-paper-s2-20261225T033058` | 1.117 |
| `sim-xval-incast4-paper-s3-20261225T043458` | `incast4-paper-s3-20261225T033154` | 1.089 |
| `sim-xval-incast4-tuned-s1-20261225T043458` | `incast4-tuned-s1-20261225T034152` | 1.103 |
| `sim-xval-incast4-tuned-s2-20261225T043458` | `incast4-tuned-s2-20261225T034244` | 1.103 |
| `sim-xval-incast4-tuned-s3-20261225T043458` | `incast4-tuned-s3-20261225T034336` | 1.106 |
| `sim-pfc-incast2-nodcqcn-s1-20261225T043458` | `incast2-nocc-s1-20261225T030520` | 1.001 |
| `sim-pfc-incast2-nodcqcn-s2-20261225T043459` | `incast2-nocc-s2-20261225T030625` | 1.001 |
| `sim-pfc-incast2-nodcqcn-s3-20261225T043459` | `incast2-nocc-s3-20261225T030732` | 1.001 |
| `sim-pfc-incast2-paper-s1-20261225T043459` | `incast2-paper-s1-20261225T031144` | 1.017 |
| `sim-pfc-incast2-paper-s2-20261225T043459` | `incast2-paper-s2-20261225T031214` | 1.009 |
| `sim-pfc-incast2-paper-s3-20261225T043459` | `incast2-paper-s3-20261225T031247` | 1.025 |
| `sim-pfc-incast2-tuned-s1-20261225T043459` | `incast2-tuned-s1-20261225T031317` | 1.048 |
| `sim-pfc-incast2-tuned-s2-20261225T043459` | `incast2-tuned-s2-20261225T031347` | 1.044 |
| `sim-pfc-incast2-tuned-s3-20261225T043459` | `incast2-tuned-s3-20261225T031417` | 1.042 |
| `sim-pfc-incast4-nodcqcn-s1-20261225T043459` | `incast4-nocc-s1-20261225T031615` | 1.000 |
| `sim-pfc-incast4-nodcqcn-s2-20261225T043459` | `incast4-nocc-s2-20261225T031902` | 1.000 |
| `sim-pfc-incast4-nodcqcn-s3-20261225T043459` | `incast4-nocc-s3-20261225T032149` | 1.000 |
| `sim-pfc-incast4-paper-s1-20261225T043459` | `incast4-paper-s1-20261225T033004` | 1.057 |
| `sim-pfc-incast4-paper-s2-20261225T043459` | `incast4-paper-s2-20261225T033058` | 1.041 |
| `sim-pfc-incast4-paper-s3-20261225T043500` | `incast4-paper-s3-20261225T033154` | 1.056 |
| `sim-pfc-incast4-tuned-s1-20261225T043500` | `incast4-tuned-s1-20261225T034152` | 1.066 |
| `sim-pfc-incast4-tuned-s2-20261225T043500` | `incast4-tuned-s2-20261225T034244` | 1.064 |
| `sim-pfc-incast4-tuned-s3-20261225T043500` | `incast4-tuned-s3-20261225T034336` | 1.064 |
| `sim-pfc-incast7-nodcqcn-s1-20261225T043500` | `incast7-nocc-s1-20261225T034655` | 1.000 |
| `sim-pfc-incast7-nodcqcn-s2-20261225T043500` | `incast7-nocc-s2-20261225T035109` | 1.000 |
| `sim-pfc-incast7-nodcqcn-s3-20261225T043500` | `incast7-nocc-s3-20261225T035524` | 1.000 |
| `sim-pfc-incast7-paper-s1-20261225T043501` | `incast7-paper-s1-20261225T041017` | 1.012 |
| `sim-pfc-incast7-paper-s2-20261225T043501` | `incast7-paper-s2-20261225T041146` | 1.005 |
| `sim-pfc-incast7-paper-s3-20261225T043501` | `incast7-paper-s3-20261225T041315` | 1.006 |
| `sim-pfc-incast7-tuned-s1-20261225T043501` | `incast7-tuned-s1-20261225T041444` | 1.017 |
| `sim-pfc-incast7-tuned-s2-20261225T043502` | `incast7-tuned-s2-20261225T041618` | 1.017 |
| `sim-pfc-incast7-tuned-s3-20261225T043502` | `incast7-tuned-s3-20261225T041751` | 1.018 |
| `sim-victim-s1-20261225T043502` | nothing |  |
| `sim-star-2-s1-20261225T043502` | nothing |  |
| `sim-star-4-s1-20261225T043502` | nothing |  |
| `sim-star-8-s1-20261225T043502` | nothing |  |
| `sim-star-16-s1-20261225T043502` | nothing |  |
| `sim-star-32-s1-20261225T043502` | nothing |  |
| `sim-star-64-s1-20261225T043502` | nothing |  |
