# AI-Fabric-Bench: PROJECT_SPEC.md

Project 3 of the networking and AI portfolio, after Agent-Traffic-Gateway and Verified-Change-Agent.
Repo: github.com/hanksqt/AI-Fabric-Bench (local path ~/code/AI-Fabric-Bench).
Spec written and checked on 2026-12-24.

A small rail-optimized leaf-spine fabric on one laptop reproduces the two problems that slow AI training traffic (ECMP collisions and late congestion control), fixes each one, and measures the change in job completion time (JCT) with repeated, seeded runs.

## How to use this file

1. Claude Code reads the whole file once at the start, then works one phase at a time from Section 5. Every phase can be built from its own section plus Sections 0 to 4, using only what earlier phases built.
2. Before any work in a session, follow Section 0. The same rule is in the CLAUDE.md text in Section 8, because Claude Code reads CLAUDE.md every session.
3. A phase is done only when its `make check-pN` prints the expected output shown in that phase. Do not start phase N+1 while `make check-pN` fails. Earlier checks must keep passing: `make check-all` runs every check built so far.
4. Words in capitals in square brackets are labels that must survive into code comments, reports and the README:
   1. [REAL] means the Linux kernel or FRR does it for real (forwarding, BGP, ECMP hashing, tc shaping, RED marking, ICMP).
   2. [EMULATED] means our own userspace code plays the part of hardware that is not present (RoCEv2 transport and DCQCN in Python, NVLink as a shaped veth).
   3. [SIMULATED] means a discrete-event model computes it and no packet moves (PFC, and anything at real link speed).
5. "Not verified" marks a fact that could not be checked while writing this spec. Each one has a phase step or an open item (Appendix C) that settles it on Hank's machine.
6. Numbers in this file that came from math or prototypes run while writing it are marked "predicted". The lab replaces them with measured values; a large gap is a finding to explain, not a reason to tune the code toward the prediction.
7. Machine facts (CPU cores, kernel config, Docker type) were requested from Hank as one command block that writes `~/afb-preflight.txt`. If that file exists, Phase 0 reads it. If not, Phase 0 measures the same things itself. Nothing waits for a reply.
8. When something breaks, check Appendix A first.
9. Working rules that apply to every phase:
   1. CLAUDE.md is gitignored and never committed or pushed.
   2. CI runs on free GitHub runners with no API key and no secrets. This project calls no AI API at all.
   3. Claude Code stops and waits only for sudo, a password, or `gh auth login`. It also asks before creating any git tag or GitHub release. Everything else it does without asking.
   4. Commits are small, one per numbered step or per passing test group, with messages in the form `phaseN: what changed`.

## 0 The automatic skill rule

This rule applies to every session, every phase and every change in the kind of work.

1. At the start of every phase, check the list of available skills, load every skill that fits the work, and follow it.
2. Check again whenever the kind of work changes. The kinds of work are: planning, writing code, testing, debugging, reviewing, checking that it works, and writing docs. Moving from writing code to running a failing test is a change; so is moving from a passing test to writing the README.
3. If two skills overlap, use the more specific one for this work and drop the general one.
4. Never wait for Hank to name a skill, and never ask whether to use one. If a skill fits, load it and follow it.
5. Skill instructions shape how the work is done. They never override this spec's decisions, versions, working rules or check outputs. If a skill and this spec conflict, follow the spec and say in the commit message what was skipped.
6. Skills are added and changed over time, so this file names none. Always use the live list.

## 1 Goal and scope

### 1.1 Goal

Build a benchmark that a reviewer can rerun on a laptop and that answers three questions with numbers:

1. How much do ECMP collisions slow a collective when rail traffic has to cross the spines, and how much of that do QP scaling and path-aware entropy recover?
2. How much does congestion control that reacts late (or over-reacts) slow an incast, and how much do early ECN marking, collective-tuned DCQCN and receiver-driven admission recover?
3. What would PFC have done instead, with its pause storms and victim flows, at lab speed and at real 40 Gbps speed?

### 1.2 What gets built

1. A Containerlab fabric: 2 rail leaves, 4 spines, 8 GPU containers (4 servers with 2 GPUs each), FRR eBGP with 4-way ECMP, Linux L4 hashing. [REAL]
2. tc on every port: HTB for the link rate, RED for ECN marking, a strict-priority class for ACKs and CNPs. [REAL]
3. A userspace RoCEv2 transport in each GPU container: real BTH, RETH, AETH and ICRC on UDP port 4791, Go-Back-N reliability, and DCQCN in the sender. [EMULATED]
4. Collectives on top of it (ring AllReduce in rail-aligned and rail-unaware order, AllToAll, N:1 incast) and a JCT harness. [EMULATED traffic, REAL clock]
5. A discrete-event simulator in C for the same topology, with PFC. [SIMULATED]
6. A benchmark suite that runs every scenario with fixed seeds, reports the spread, and writes REPORT.md with every number labelled real, emulated or simulated.

### 1.3 In scope

1. IPv4 only, one lossless-candidate traffic class for data, one strict-priority class for control.
2. One job at a time on the fabric.
3. Link rate set low (default 100 Mbit/s) and every time constant scaled to match (Section 2.6).
4. The IETF BMWG/BPM draft's KPIs that make sense at this size: JCT, JCT ratio to roofline, bus bandwidth, MMR, JFI, ECN marks, drops, DCQCN convergence time, PFC pause counts (simulated).

### 1.4 Out of scope

1. Real RDMA verbs, kernel bypass, GPUs, RDMA NICs, custom kernels, SmartNIC offloads.
2. PFC on the emulated fabric (veth links have no PAUSE). PFC exists only in the simulator.
3. Multi-tenant scheduling, failure injection beyond what a scenario names, IPv6, VXLAN, telemetry pipelines, dashboards.
4. Any claim about absolute performance of real hardware. The lab measures relative effects under stated scaling.

### 1.5 Project success criteria (pass or fail)

1. `make check-all` passes on Hank's laptop and the CI workflow is green on GitHub's free runners.
2. Outside check 1: TShark (4.6.4 on Hank's Ubuntu 26.04 and on the ubuntu-26.04 CI runner) decodes every captured emulator packet as RoCEv2 (protocol column `RRoCE`) with the opcode, QP and PSN the emulator logged (Phase 3).
3. Outside check 2: uncongested rail-aligned ring AllReduce JCT lands within 1.00 to 1.05 times the theoretical ring time (Phase 6).
4. Outside check 3: the PFC simulator reproduces the hand-calculated single-link pause timeline exactly and the published DCQCN paper parking-lot share within 5% of line rate (Phase 9).
5. REPORT.md shows, with seeds and spread: rail-unaware ring JCT ratio with random ECMP near the predicted 2.1, path-aware entropy near 1.0, QP scaling in between; incast JCT and drops for no CC, late CC, paper DCQCN, tuned DCQCN and receiver-driven admission; PFC pause and victim-flow results from the simulator.
6. Every number in REPORT.md carries a [REAL], [EMULATED] or [SIMULATED] label and a run id that `make rerun RUN=<id>` reproduces.

### 1.6 What Hank can and cannot claim from this project

1. Can claim: built a benchmark that reproduces ECMP hash collisions and congestion control timing problems on a real Linux routed fabric, with an emulated RoCEv2 transport whose packets Wireshark decodes, and measured the effect of standard fixes with seeded, repeated runs.
2. Can claim: built and validated a PFC discrete-event simulator against hand calculations and a published result.
3. Cannot claim: RDMA performance numbers, real NIC behavior, real PFC behavior on hardware, or that any result holds at 400 Gbps without the scaling argument in Section 2.6.

## 2 Background I need to understand

Read this section before Phase 1. Every number here is either from a cited source (Appendix B) or computed while writing this spec, and the computed ones say so.

### 2.1 Collective traffic and the roofline

1. Data-parallel training ends every iteration with a collective. The one that matters most is AllReduce: every rank starts with a buffer of S bytes and ends with the element-wise sum of all ranks' buffers.
2. Ring AllReduce splits the buffer into n chunks of S/n bytes and runs 2(n minus 1) steps: n minus 1 reduce-scatter steps, then n minus 1 all-gather steps. In every step each rank sends one chunk to its successor and receives one from its predecessor. Step k+1 on a rank cannot start until that rank has fully received its step k chunk.
3. With every rank sending at bandwidth B, the best possible time is t = 2(n minus 1)/n × S/B. This is the formula in NVIDIA nccl-tests PERFORMANCE.md, which also defines bus bandwidth busbw = algbw × 2(n minus 1)/n for AllReduce and algbw × (n minus 1)/n for AllGather, ReduceScatter and AllToAll, where algbw = S/t.
4. AllToAll (expert parallelism in MoE models) sends S/n bytes from every rank to every other rank at once. It is bounded by each rank's NIC: here each rank pushes 6 of its 7 chunks through the fabric NIC (the seventh goes over NVLink), so the NIC-bound time is (6/8) × S/B.
5. Incast is N senders writing to one receiver at the same time. It happens at the end of AllToAll phases, in parameter-server style gathers, and in pipeline stalls. Its best time is N × M / B for M bytes per sender, because the receiver's downlink is the bottleneck.
6. The IETF draft (draft-calabria-bpm-ai-fabric-training-bench-00, Sections 4.1 and 10.1) defines JCT as wall-clock time per iteration including compute, and the JCT ratio as measured JCT divided by roofline JCT. This project reports the JCT ratio everywhere because it does not depend on the link rate, so lab numbers can be compared across rates and with the simulator.
7. This project's roofline uses the payload rate the wire can actually carry, B_eff = R × (1024/1082) × (1 minus a), where R is the link rate counted in L2 frame bytes (what HTB counts), 1024/1082 is payload over frame size for a full data packet, and a = 62/(32 × 1082 + 62) = 0.00179 is the share of the NIC used by ACK frames (one 62 byte ACK per 32 data frames, sent on the same NIC as that rank's own data). At R = 100 Mbit/s, B_eff = 11.8088 MB/s (computed).
8. Predicted ring AllReduce roofline at R = 100 Mbit/s, n = 8: S = 4 MiB takes 0.6216 s with 44.40 ms per step; S = 16 MiB takes 2.4863 s. The roofline function in code computes exact wire bytes per message (including the 16 byte RETH and 4 byte immediate) rather than using this approximation.

### 2.2 Rail-optimized leaf-spine, and which flows cross the spines

1. A rail-optimized fabric connects GPU r of every server to rail leaf r. Here there are 4 servers with 2 GPUs each, so rail 0 is leaf0 with gpu00, gpu10, gpu20 and gpu30, and rail 1 is leaf1 with gpu01, gpu11, gpu21 and gpu31. The two GPUs inside a server talk over NVLink, never over the fabric.
2. Same-rail traffic (different servers, same rail) goes GPU to leaf to GPU and never touches a spine, so it never meets ECMP. Only cross-rail traffic between different servers goes leaf to spine to leaf, and only that traffic is hashed across the 4 spines. Alibaba HPN (SIGCOMM 2024, Section 5.2) reports that rail optimization "significantly reduces traffic crossing the Aggregation layer", and that cross-rail traffic is handled with intra-host forwarding plus inter-host forwarding.
3. Therefore the topology causes the ECMP problem only when a collective's rank order or pattern creates cross-rail flows. The tables below list every flow and its path. They are generated from the same data as the addressing tables in Section 3.

Rail-aligned ring (NCCL-style order gpu00, gpu01, gpu11, gpu10, gpu20, gpu21, gpu31, gpu30). Every inter-server hop stays on one leaf, so no flow is hashed:

| Ring edge | Sender | Receiver | Path |
|---|---|---|---|
| 1 | gpu00 (rank 0) | gpu01 (rank 1) | nvlink |
| 2 | gpu01 (rank 1) | gpu11 (rank 3) | same leaf (leaf1) |
| 3 | gpu11 (rank 3) | gpu10 (rank 2) | nvlink |
| 4 | gpu10 (rank 2) | gpu20 (rank 4) | same leaf (leaf0) |
| 5 | gpu20 (rank 4) | gpu21 (rank 5) | nvlink |
| 6 | gpu21 (rank 5) | gpu31 (rank 7) | same leaf (leaf1) |
| 7 | gpu31 (rank 7) | gpu30 (rank 6) | nvlink |
| 8 | gpu30 (rank 6) | gpu00 (rank 0) | same leaf (leaf0) |

Rail-unaware ring (plain rank order, as happens when the topology is not detected or the launcher ignores rails). Four flows cross the spines, all from leaf1 to leaf0, all sharing leaf1's four uplinks:

| Ring edge | Sender | Receiver | Path |
|---|---|---|---|
| 1 | gpu00 (rank 0) | gpu01 (rank 1) | nvlink |
| 2 | gpu01 (rank 1) | gpu10 (rank 2) | spine (leaf1 to leaf0) |
| 3 | gpu10 (rank 2) | gpu11 (rank 3) | nvlink |
| 4 | gpu11 (rank 3) | gpu20 (rank 4) | spine (leaf1 to leaf0) |
| 5 | gpu20 (rank 4) | gpu21 (rank 5) | nvlink |
| 6 | gpu21 (rank 5) | gpu30 (rank 6) | spine (leaf1 to leaf0) |
| 7 | gpu30 (rank 6) | gpu31 (rank 7) | nvlink |
| 8 | gpu31 (rank 7) | gpu00 (rank 0) | spine (leaf1 to leaf0) |

AllToAll (each of 8 ranks sends to 7 peers, 56 flows). Per rank: 1 NVLink flow, 3 same-leaf flows, 3 spine flows:

| AllToAll flow class | Flows |
|---|---|
| nvlink | 8 |
| same leaf (leaf0) | 12 |
| same leaf (leaf1) | 12 |
| spine (leaf0 to leaf1) | 12 |
| spine (leaf1 to leaf0) | 12 |

N:1 incast to gpu00 (the target is addressed by its fabric IP, so even gpu01 reaches it through the fabric):

| Incast | Senders | Same leaf | Through spines |
|---|---|---|---|
| 2:1 | gpu10, gpu11 | 1 | 1 |
| 4:1 | gpu10, gpu20, gpu11, gpu21 | 2 | 2 |
| 7:1 | gpu10, gpu20, gpu30, gpu01, gpu11, gpu21, gpu31 | 3 | 4 |

4. The incast bottleneck is leaf0's egress port toward gpu00 (leaf0 eth5) in every case. Spine flows can also collide on uplinks, but each carries at most R/N there, so the uplinks are never the bottleneck in an incast.

### 2.3 ECMP hashing and why it collides

1. Linux picks a multipath next hop by hashing the packet and comparing the hash with each next hop's threshold (hash-threshold ECMP). `net.ipv4.fib_multipath_hash_policy` selects the fields: 0 is L3 (default), 1 is the L4 5-tuple, 2 is L3 or inner L3, 3 is a custom set chosen by `fib_multipath_hash_fields` (Linux ip-sysctl.rst). This lab sets policy 1 on every switch, the same 5-tuple hashing a switch ASIC does by default.
2. The hash key comes from `fib_multipath_hash_seed`, a per-namespace sysctl where 0 means a random key chosen at boot (Linux ip-sysctl.rst). Hank's WSL kernel is 6.18.58.1 (from `wsl --version`, 2026-12-24), which has it; v6.6 did not. The lab pins the seed to 2026 on both leaves so the 5-tuple to spine mapping survives WSL restarts. The kernel docs also say a seed's next hop distribution is not guaranteed to stay the same across kernel versions, and CI runs a different kernel, so the lab never assumes a mapping: it probes before every run (Section 3.5).
3. A RoCEv2 flow's 5-tuple is (src IP, dst IP, UDP, src port, 4791). The destination port is always 4791, so the only entropy between a fixed pair of GPUs is the UDP source port. Meta (SIGCOMM 2024, Section 4.2) found entropy stayed low because "destination UDP ports remained identical".
4. The rail-unaware ring puts 4 long-lived flows onto 4 uplinks with independent uniform hashes. Exact enumeration of all 256 assignments (computed):
   1. All 4 on different spines: 24/256 = 9.375%. Step time ratio 1.
   2. Worst link carries 2 flows: 180/256 = 70.31%. Ratio 2.
   3. Worst link carries 3 flows: 48/256 = 18.75%. Ratio 3.
   4. All 4 on one link: 4/256 = 1.5625%. Ratio 4.
   5. Expected step time ratio: 2.125. Because each ring edge keeps its QP (and its source port) for the whole job, every step of every iteration sees the same collision, so the JCT ratio equals the step ratio.
5. QP scaling splits each flow over Q queue pairs with different source ports (Meta: QP=4 for ranking models, a factor of 16 for LLMs). With max-min fair sharing of 4Q subflows over 4 uplinks, the predicted expected ratio is (Monte Carlo, 4000 samples for Q of 2 and 4, 1500 for 8 and 16, seed 20261224):

| Q per flow | Expected ratio | p50 | p95 | Chance of ratio 1 |
|---|---|---|---|---|
| 1 | 2.125 (exact) | 2.0 | 3.0 | 9.4% |
| 2 | 1.765 | 1.50 | 2.50 | 3.8% |
| 4 | 1.537 | 1.50 | 2.00 | 1.5% |
| 8 | 1.368 | 1.375 | 1.75 | 0.5% |
| 16 | 1.260 | 1.25 | 1.50 | 0.2% |

6. More QPs help slowly, because the worst of 4 bins only approaches the mean like the square root of the bin load. Path-aware entropy instead picks source ports whose measured path puts exactly one flow on each uplink, giving a predicted ratio of 1.000. Meta's equivalent is centralized traffic engineering, which beat E-ECMP by 5 to 10% in a 128-GPU benchmark (Section 4.4.2) but was fragile under multiple link failures, so E-ECMP became their primary scheme (Section 4.4.3).
7. E-ECMP (Meta Section 4.2.2) has the switch also hash the RoCE destination QP field, using the ASIC's user-defined field support, and gave "up to 40%" AllReduce improvement. Linux cannot hash on bytes inside the UDP payload, so this lab cannot do E-ECMP and does not pretend to.
8. Packet spraying gives every packet its own entropy. Ultra Ethernet puts an Entropy Value in the UDP source port (UE 1.0 design paper, Sections 2.1 and 3.3.5) and uses reliable unordered delivery (RUD) with a receive bitmap, so reordering is harmless. RoCEv2 RC expects in-order delivery and would treat reordering as loss. The stretch phase (Phase 11) shows both.
9. AllToAll in this 1:1 fabric is NIC-bound: predicted mean ratio 1.023, p95 1.167 (300 samples). Collisions show up in link counters (MMR, JFI) but barely in JCT. With uplinks shaped to half rate (2:1 oversubscription) the balanced ratio is 1.333 and random ECMP raises the predicted mean to 1.80. Meta's Table 1 says AllToAll "needs full bisection bandwidth" while AllReduce tolerates oversubscription, which matches this.

### 2.4 RoCEv2 essentials

1. RoCEv2 carries InfiniBand transport over UDP/IP: Ethernet, IPv4, UDP with destination port 4791, the 12 byte Base Transport Header (BTH), optional extension headers, payload, and a 4 byte invariant CRC (ICRC). The exact layouts this project uses are in Section 3.7, checked against Wireshark 4.2.2 and scapy 2.8.0 while writing this spec.
2. Reliable Connected (RC) queue pairs number every packet with a 24 bit PSN. The responder accepts only the next expected PSN. On a gap it sends one NAK (AETH syndrome 0x60, PSN sequence error) and drops everything until the missing PSN arrives. The requester then resends from that PSN. This is Go-Back-N: one loss costs a whole window of retransmissions, which is why RoCEv2 deployments want a lossless fabric.
3. Lossless Ethernet uses Priority Flow Control (IEEE 802.1Qbb). When a switch's ingress buffer for a priority passes Xoff, it sends a PAUSE frame upstream; when it falls below Xon, it sends a zero-quanta PAUSE (XON). Bytes already on the wire, plus the frame being sent when the PAUSE arrives, still land, so each ingress port needs headroom above Xoff.
4. Headroom bound used in this project's simulator (derived for its event model in Section 3.11): H = 2 × C × d + 2 × MTU + 64 bytes, for link rate C, one-way propagation delay d and maximum frame MTU. At C = 100 Mbit/s (12.5 bytes per µs), d = 10 µs, MTU = 1082: H = 250 + 2164 + 64 = 2478 bytes.
5. PFC pauses a whole port and priority, not a flow. The DCQCN paper (Section 2.2) shows two consequences on 40 Gbps hardware: unfairness (a flow alone on an ingress port got about 20 Gbps while flows sharing another port got less, the "parking lot problem") and victim flows (a flow to an idle receiver dropped from an expected 20 Gbps to about 10, then about 4.5 Gbps as more incast senders were added).
6. Meta uses "DSCP-based PFC and a single lossless queue" with a PFC watchdog at 200 ms (Sections 5.1 and 6.3.2).

### 2.5 ECN and DCQCN

1. DCQCN (Zhu et al., SIGCOMM 2015) has three parts.
   1. Congestion point (CP), the switch: marks ECN CE on packets at an egress queue q with probability 0 below Kmin, Pmax × (q minus Kmin)/(Kmax minus Kmin) between Kmin and Kmax, and 1 above Kmax.
   2. Notification point (NP), the receiver NIC: sends a CNP right away for the first marked packet of a flow, then at most one CNP per flow per N µs, and only if a marked packet arrived in that window.
   3. Reaction point (RP), the sender NIC, per QP with current rate RC, target rate RT and alpha:
      1. On a CNP: RT = RC, RC = RC × (1 minus alpha/2), alpha = (1 minus g) × alpha + g, and reset the increase counters.
      2. If no CNP arrives for K: alpha = (1 minus g) × alpha.
      3. Rate increase events come from a timer T and a byte counter BC. For the first F events (fast recovery) RC = (RT + RC)/2. After that, additive increase RT = RT + R_AI then RC = (RT + RC)/2. When both counters exceed F, hyper increase RT = RT + i × R_HAI.
2. The paper's deployed values (Figure 14 and Table 2): Kmin 5 KB, Kmax 200 KB, Pmax 1%, g 1/256, K 55 µs, timer 55 µs, byte counter 10 MB, F 5, R_AI 40 Mbps, CNP interval 50 µs, all at 40 Gbps. The paper gives no R_HAI value; this project uses R_HAI = 10 × R_AI, the ratio of NVIDIA's firmware defaults (rpg_ai_rate 5 Mb/s, rpg_hai_rate 50 Mb/s, DOCA DCQCN parameters page).
3. Meta (Section 5.2.1) deployed DCQCN at 200G, found it hard to tune for collectives, relaxed the ECN threshold to 5 MB, and at 400G "proceeded without DCQCN", using PFC plus receiver-driven admission: a sender posts an RDMA write only after a clear-to-send from the receiver (Section 5.2.2).
4. A prototype written for this spec (packet-level Python model of an N:1 incast with Go-Back-N, 2 MiB per sender, 1 MB port buffer, seeds 1 to 3) predicts why. With the paper's values scaled to lab speed, alpha starts at 1 and decays with g = 1/256, so every CNP roughly halves the rate, the target rate RT ratchets down with each cut, and above RT the rate climbs by only R_AI per timer: incast JCT ratio 2.9 for 2:1, 3.8 for 4:1, 2.4 for 7:1. Marking that starts late (Kmin at 75% of the buffer) still overflows and drops. A collective-tuned profile (faster alpha adaptation, faster timers, larger R_AI, steeper marking, shorter CNP interval) predicted 1.13 to 1.16 with no drops up to 4:1. These are predictions; Phase 8 measures them and Phase 9 recomputes them in C.
5. This project's name for the problem is "late congestion control": the control loop runs on a slower timescale than the collective's burst. It either reacts after the buffer is already full (drops, then Go-Back-N storms) or keeps cutting after the burst has moved on (idle link). Both make JCT worse.

### 2.6 Scaling every setting to lab speed

1. Python cannot run 55 µs timers or send at 40 Gbps. Instead of changing the protocol, the lab slows time. Let s = R_lab / R_ref, with R_ref = 40 Gbps (the DCQCN paper's speed). At R_lab = 100 Mbit/s, s = 1/400.
2. Substitute R' = s × R for every rate and t' = t/s for every time. A queue fed by flows summing to ΣR and drained at C changes by dq/dt = ΣR minus C. In lab time, dq/dt' = (dq/dt)(dt/dt') = s(ΣR minus C) = ΣR' minus C'. So queue depths in bytes are unchanged, and so are byte thresholds, byte counters and message sizes.
3. The RP updates are multiplicative (alpha, the rate cut) or additive per timer tick (R_AI per T). With R_AI' = s × R_AI and T' = T/s, the increase slope R_AI/T scales by s squared, exactly like every other rate change in the dilated system. The marking probability depends only on bytes. So every DCQCN trajectory in lab time is the 40 Gbps trajectory stretched by 400.
4. The one quantity the lab cannot dilate is base round-trip time. A real 40 Gbps fabric RTT of about 8 µs would scale to 3.2 ms; the lab's is about 0.1 ms of veth plus 0.2 to 1 ms of Python. The DCQCN feedback delay is the CNP interval plus RTT: real 50 + 8 = 58 µs, which scales to 23.2 ms, while the lab gives 20 + about 1 = 21 ms. The lab's loop is about 10% faster than a dilated real one. REPORT.md states this.
5. Lab values at R_lab = 100 Mbit/s. The code stores profiles in reference units (at 40 Gbps) and scales them from one setting, `fabric.rate_bps`, so changing the rate rescales everything:

| Setting | Paper value at 40 Gbps | Rule | Lab value at 100 Mbit/s |
|---|---|---|---|
| Kmin | 5 KB | bytes unchanged | 5 KB |
| Kmax | 200 KB | bytes unchanged | 200 KB |
| Pmax | 1% | unchanged | 1% |
| g | 1/256 | unchanged | 1/256 |
| Alpha timer K | 55 µs | divide by s | 22 ms |
| Increase timer T | 55 µs | divide by s | 22 ms |
| Byte counter BC | 10 MB | bytes unchanged | 10 MB |
| Fast recovery F | 5 | unchanged | 5 |
| R_AI | 40 Mbps | multiply by s | 100 kbit/s |
| R_HAI | 400 Mbps (10 × R_AI) | multiply by s | 1 Mbit/s |
| CNP interval N | 50 µs | divide by s | 20 ms |
| Minimum rate | 1 Mbps (NVIDIA rpg_min_rate) | multiply by s | 2.5 kbit/s |
| RTO | 250 µs (project choice) | divide by s | 100 ms |
| Frame size | 1082 bytes | unchanged | 1082 bytes |

6. Consequence for runtime: every job takes 400 times longer than at 40 Gbps. A 4 MiB ring AllReduce takes 0.62 s instead of 1.55 ms, which is why the suite needs careful iteration counts (Section 6).

### 2.7 How the IETF draft's KPIs map to this lab

| Draft item (section) | This project |
|---|---|
| JCT per iteration (4.1) | Measured from the shared kernel clock, iteration end to iteration end |
| JCT ratio to roofline (10.1) | Primary KPI, roofline from Section 2.1 |
| BusBW and BusBW efficiency | Reported using nccl-tests factors, efficiency against R and against B_eff |
| ECMP with Q = 1, 4, 8, 16 QPs, MMR, JFI (8.1, 8.4) | Q = 1, 2, 4, 8, 16, MMR and JFI from uplink byte counters |
| DLB flowlets (8.2) | Out of scope |
| Spraying with OOO rate (8.3) | Phase 11 stretch |
| ECN threshold points about 100 KB, 1 MB, 5 MB (7.1) | Kmin sweep 5 KB, 100 KB, 1 MB, 5 MB |
| PFC incast N = 2 to 64, PAUSE per second, XON excluded (7.2) | Simulator, N = 2, 4, 7 on the lab topology and up to 64 on a wide star |
| DCQCN fairness convergence within 10% (7.3) | Emulated, 2 flows then 2 more at T0 |
| Burst incast 2:1 to 32:1 (5.3) | Emulated 2:1, 4:1, 7:1 |
| At least 100 iterations, avg, P50, P95, P99 | Baseline ring: 100 measured after 5 warm-up. ECMP runs: 25 measured with 10 to 20 seeds; incast runs: 50 measured with 3 seeds (Section 6.1 item 2 gives the reason). All report avg, P50, P95, P99 |
| CV, 5% illustrative | CV across seeds reported, 5% flagged |
| Warm-up | Not specified by the draft; this project discards 5 iterations (ARP, socket buffers, first DCQCN cut) |
| Rail mapping must be reported (3.2.5) | Every report prints the rank to rail table |

### 2.8 Real, emulated and simulated, part by part

| Part | Label | Why |
|---|---|---|
| Packet forwarding, routing table lookups | [REAL] | Linux kernel in each container namespace |
| BGP sessions and ECMP route install | [REAL] | FRR 10.4.4 bgpd and zebra |
| ECMP next hop choice | [REAL] | Linux fib multipath hash, policy 1 |
| Link rate | [REAL] mechanism, lab rate | tc HTB on veth; the rate is a scaled choice |
| ECN CE marking and tail drop | [REAL] | tc RED with ecn, limit in bytes |
| Strict priority for ACK and CNP | [REAL] | tc HTB prio with u32 on DSCP 48 |
| Path discovery probes | [REAL] | ICMP time exceeded from spines, read with IP_RECVERR |
| RoCEv2 headers, ICRC, PSN, Go-Back-N, ACK, NAK, CNP | [EMULATED] | Python agent over UDP sockets; packets are valid RoCEv2 on the wire |
| DCQCN RP and NP | [EMULATED] | Python state machine, scaled timers |
| NVLink | [EMULATED] | veth shaped to 2 × R |
| GPU compute time | [EMULATED] | sleep of a configured length |
| Timestamps and JCT | [REAL] | CLOCK_MONOTONIC shared by all containers on one kernel |
| PFC, PAUSE, headroom, victim flows | [SIMULATED] | C discrete-event model |
| Anything at 40 Gbps | [SIMULATED] | Same model at reference speed |
| ECMP slowdown predictions | [SIMULATED] math | Fluid max-min model (Section 2.3) |

### 2.9 Design decisions (choice, main alternative, reason)

Each entry is written so Hank can defend it in an interview. Decisions are referenced elsewhere as D1, D2 and so on.

1. D1 RoCEv2 transport.
   1. Choice: emulate RoCEv2 RC in a userspace Python agent over UDP sockets, putting real BTH, RETH, AETH and ICRC bytes on the wire.
   2. Alternative: Soft-RoCE (the rdma_rxe kernel driver) with real verbs.
   3. Reason: Hank's WSL kernel is 6.18.58.1, and Microsoft's config-wsl at tag linux-msft-wsl-6.18.58.1 has `# CONFIG_INFINIBAND is not set`, so there is no RDMA stack at all and Soft-RoCE cannot load. Custom kernels are out of scope. Owning the transport also lets the lab instrument every PSN, NAK and rate change.
2. D2 Sender implementation.
   1. Choice: Python 3.14 with non-blocking UDP sockets, C only in the simulator.
   2. Alternative: a C sender with raw sockets.
   3. Reason: measured while writing this spec, a Python loop that builds BTH and ICRC and calls sendto reached 239,741 packets per second at 4.2 µs per packet on one core, about 20 times the 11,553 frames per second that 100 Mbit/s needs (100,000,000 / (1082 × 8)). The kernel keeps doing routing, TOS and error queues for us.
3. D3 Link rate.
   1. Choice: 100 Mbit/s fabric links by default, stepping down to 50 or 25 Mbit/s if the Phase 2 bottleneck test fails.
   2. Alternative: 1 Gbit/s links.
   3. Reason: measured at 100 Mbit/s, the HTB-shaped link delivered 100.01 Mbit/s of frames with the sender at 9% and the receiver at 24% of a core. Eight agents at full duplex plus kernel forwarding fit a laptop only at this rate. Time dilation (D4) keeps the dynamics.
4. D4 Time scaling.
   1. Choice: dilate time by 1/s and keep bytes fixed (Section 2.6).
   2. Alternative: keep the paper's µs timers.
   3. Reason: userspace cannot hold 55 µs timers, and the dilation keeps every queue trajectory identical up to the RTT term.
5. D5 RoCE MTU.
   1. Choice: 1024 byte payload, 1082 byte frames.
   2. Alternative: 4096 byte payload with jumbo frames, common in production.
   3. Reason: Kmin = 5 KB is 4.6 frames at 1082 bytes but only 1.2 frames at 4096, so marking at small thresholds would be one-packet coarse.
6. D6 Port queueing.
   1. Choice: HTB root at the link rate with two classes (control, data), RED with ecn on the data class of switch ports.
   2. Alternative: tbf or netem rate on each port.
   3. Reason: tbf has no classes, so CNPs would wait behind the queue they report on. RED gives DCQCN's linear marking curve and a byte limit for tail drop.
7. D7 RED averaging.
   1. Choice: `burst` = ceil(min / avpkt), which makes tc pick Wlog 1 (computed with iproute2's tc_red_eval_ewma).
   2. Alternative: the man page's (min+min+max)/(3 × avpkt).
   3. Reason: switches mark on the instantaneous queue. Wlog 1 means the average moves halfway to the real queue on every enqueue, the closest Linux RED gets.
8. D8 Control traffic.
   1. Choice: ACK, NAK, CNP and credit packets use DSCP 48 into a strict-priority HTB class on every port; data uses DSCP 26 with ECT(0).
   2. Alternative: one FIFO for everything.
   3. Reason: production RoCE puts CNPs in a high-priority queue. In one FIFO a CNP would wait behind up to 1 MB (80 ms at 100 Mbit/s) of the congestion it reports.
9. D9 Routing.
   1. Choice: eBGP in RFC 7938 style, all spines in AS 65000, leaf0 in AS 65001, leaf1 in AS 65002, `maximum-paths 4`.
   2. Alternative: OSPF, or iBGP with route reflectors as in Routing-Lab-as-Code.
   3. Reason: it is the standard AI and DC fabric design. Because the spines share one ASN, all four paths have the identical AS path 65000 65002, so multipath works without `bgp bestpath as-path multipath-relax`.
10. D10 Hash fields.
    1. Choice: `fib_multipath_hash_policy` 1 (5-tuple).
    2. Alternative: policy 3 with a custom field set.
    3. Reason: policy 1 matches switch defaults. No policy can add the BTH destination QP, so E-ECMP is impossible on Linux and is discussed, not built.
11. D11 Path discovery.
    1. Choice: TTL 2 probes on the QP's own socket, reading the spine's ICMP time exceeded with IP_RECVERR (MSG_ERRQUEUE).
    2. Alternative: compute the kernel hash offline.
    3. Reason: the hash algorithm is not a stable interface (the kernel docs say a seed's mapping may change between kernel versions), WSL updates its kernel on its own, and CI runs another kernel. In a namespace mock-up of this fabric built while writing the spec, the probe's spine matched the data path for 40 of 40 source ports.
12. D12 ECMP fixes.
    1. Choice: QP scaling and path-aware entropy, plus packet spraying as a stretch.
    2. Alternative: E-ECMP or flowlet DLB.
    3. Reason: both alternatives need switch ASIC features Linux does not have. QP scaling is Meta's deployed fix; path-aware entropy is the host-side form of their centralized TE.
13. D13 NVLink.
    1. Choice: a direct veth between the two GPUs of a server, shaped to 2 × R.
    2. Alternative: unshaped veth, or no NVLink at all.
    3. Reason: unshaped, one Python sender spins a core at about 1.8 Gbit/s and steals CPU from the measurement. Without NVLink the rail-aligned ring would have to cross the spines. At 2 × R an NVLink hop is never the slowest edge of a ring step.
14. D14 Baseline collective.
    1. Choice: NCCL-style rail-aligned ring as the uncongested baseline and outside check 2.
    2. Alternative: hierarchical 2D AllReduce.
    3. Reason: the rail-aligned ring has the same 2(n minus 1)/n roofline as the rail-unaware ring, so the only difference between them is ECMP. That isolates the effect.
15. D15 Reliability.
    1. Choice: Go-Back-N with cumulative ACKs every 32 packets, one NAK per gap, RTO as a backstop.
    2. Alternative: selective repeat.
    3. Reason: RoCEv2 RC is in-order and NICs use Go-Back-N. Selective repeat appears only in the spraying stretch, as the Ultra Ethernet RUD comparison.
16. D16 DCQCN timers.
    1. Choice: lazy timers. On every send opportunity and every CNP, the RP first applies all K and T expiries that fell before that moment, in time order.
    2. Alternative: real timers in the event loop.
    3. Reason: the loop wakes 0.1 to 1 ms late, which would distort a 0.4 ms K. The rate only matters when a packet is sent, so catching up at that moment gives exact hardware semantics.
17. D17 Orchestration.
    1. Choice: the host CLI starts agents with `docker exec` and exchanges job and result files through a bind-mounted run directory.
    2. Alternative: a control protocol over the management network.
    3. Reason: no listening control port to build, secure or debug; `docker exec` behaves the same on the laptop and on CI runners; and the files form a complete audit trail of every run.
18. D18 Clock.
    1. Choice: CLOCK_MONOTONIC in every container.
    2. Alternative: PTP or NTP between hosts.
    3. Reason: all containers share one kernel, so the monotonic clock is the same clock everywhere and one-way latency is exact.
19. D19 Socket buffers.
    1. Choice: agents run as root inside their privileged containers and use SO_RCVBUFFORCE and SO_SNDBUFFORCE, then chown every output file to Hank's uid and gid.
    2. Alternative: raise `net.core.rmem_max` on the host.
    3. Reason: the host sysctl needs sudo after every WSL restart; root-owned output would need sudo to delete.
20. D20 Queue sampling.
    1. Choice: a sampler process inside each switch container reads `tc -s -j qdisc show` every 20 ms.
    2. Alternative: poll from the host with `docker exec`.
    3. Reason: one `docker exec` costs tens of milliseconds, too slow and too noisy for a 20 ms sample.
21. D21 Simulator language.
    1. Choice: C11, one binary, no dependencies.
    2. Alternative: extend the Python prototype.
    3. Reason: collectives at 40 Gbps reference speed need on the order of 10^8 events, and the Python prototype already took a second for a 2 MiB incast at lab speed.
22. D22 Simulator time.
    1. Choice: integer picoseconds.
    2. Alternative: floating seconds.
    3. Reason: frame times are exact integers in ps at 100 Mbit/s (1082 bytes is 86,560,000 ps) and at 40 Gbps (216,400 ps), so hand-calculated timelines can be checked for equality.
23. D23 One schedule.
    1. Choice: one Python schedule generator turns a scenario into transfers with dependencies; the emulator runs it and the simulator imports it.
    2. Alternative: separate traffic models.
    3. Reason: cross-validation is meaningless unless both run the same flows.
24. D24 FRR version.
    1. Choice: quay.io/frrouting/frr:10.4.4.
    2. Alternative: 10.7.1, the newest release tag on 2026-12-24.
    3. Reason: 10.4.4 already runs in Hank's Routing-Lab-as-Code CI, and the copied JSON helpers were written against its output.
25. D25 Containerlab privileges.
    1. Choice: sudo-less containerlab through the clab_admins group (SUID binary since 0.63.0).
    2. Alternative: `sudo containerlab` as in Routing-Lab-as-Code.
    3. Reason: Claude Code stops for every sudo. One sudo in Phase 0 replaces one per deploy. CI keeps `sudo` because runners have passwordless sudo.
26. D26 Agent dependencies.
    1. Choice: the agent and sampler use only the Python standard library and run from a read-only bind mount.
    2. Alternative: install packages into the GPU image.
    3. Reason: no pip install inside containers, no image rebuild when code changes, identical code on host and container.
27. D27 Seeds.
    1. Choice: a seed fixes source ports, start jitter and every random choice in our code. Kernel RED randomness and scheduling are not seedable, so runs repeat per seed and the spread is reported.
    2. Alternative: fully deterministic runs.
    3. Reason: impossible on a live kernel; honest spread is better than false precision.
28. D28 Port buffer.
    1. Choice: 1 MB per switch egress port by default, 6 MB for the deep-buffer variant, 12 MB for the threshold sweep.
    2. Alternative: model the DCQCN paper switch's 12 MB shared buffer with dynamic thresholds.
    3. Reason: tc gives per-port static limits. 1 MB separates the CC profiles clearly in the prototype.
29. D29 Congestion fixes.
    1. Choice: collective-tuned DCQCN and receiver-driven admission (credits from the receiver).
    2. Alternative: DCQCN tuning only.
    3. Reason: Meta replaced DCQCN with receiver-driven admission for collectives, and Ultra Ethernet's RCCC is the same idea, so both deserve a measurement.
30. D30 Reuse.
    1. Choice: copy `verify/frrjson.py`, `verify/report.py` and the BGP check style from Routing-Lab-as-Code (commit 5c5ff3c), and depend on Packet_Analyzer's `netsniff` package pinned to commit 31338fe.
    2. Alternative: rewrite both.
    3. Reason: Routing-Lab-as-Code is not an installable package, so its helpers are copied with a header naming the source commit. netsniff is an installable, MIT-licensed, stdlib-only package with the pcap reader and IPv4/UDP decoders this project needs.

## 3 Architecture

### 3.1 Topology diagram

Columns are servers. Each server holds two GPUs joined by NVLink. Every leaf has one link to every spine: leaf r port eth s goes to spine s port eth(r+1).

```
                 +--------+     +--------+     +--------+     +--------+
 AS 65000        | spine1 |     | spine2 |     | spine3 |     | spine4 |
                 +--------+     +--------+     +--------+     +--------+
                 eth1  eth2     eth1  eth2     eth1  eth2     eth1  eth2
                  |     :        |     :        |     :        |     :
                  |     :........|.....:........|.....:........|.....:.......
                  |              |              |              |            :
                 eth1           eth2           eth3           eth4          :
              +--------------------------------------------------------+   :
 AS 65001     | leaf0  (rail 0)   lo 10.0.2.1                          |   :
              +--------------------------------------------------------+   :
                 eth5           eth6           eth7           eth8          :
                  |              |              |              |            :
               +-----+        +-----+        +-----+        +-----+         :
 server 0..3   |gpu00|        |gpu10|        |gpu20|        |gpu30|         :
 rail 0 GPUs   +-----+        +-----+        +-----+        +-----+         :
                  | NVLink       | NVLink       | NVLink       | NVLink     :
                  | (eth2)       | (eth2)       | (eth2)       | (eth2)     :
               +-----+        +-----+        +-----+        +-----+         :
 rail 1 GPUs   |gpu01|        |gpu11|        |gpu21|        |gpu31|         :
               +-----+        +-----+        +-----+        +-----+         :
                  |              |              |              |            :
                 eth5           eth6           eth7           eth8          :
              +--------------------------------------------------------+   :
 AS 65002     | leaf1  (rail 1)   lo 10.0.2.2                          |   :
              +--------------------------------------------------------+   :
                 eth1           eth2           eth3           eth4          :
                  :..............:..............:..............:............:
                      dotted lines: leaf1 eth s to spine s eth2
```

Counts: 14 containers (4 spines, 2 leaves, 8 GPUs), 8 fabric links, 8 GPU links, 4 NVLink links, 20 veth pairs in total.

### 3.2 Nodes and images

| Node | Kind | Image (built in Phase 1) | Based on | Role |
|---|---|---|---|---|
| spine1 to spine4 | linux | `afb-switch:10.4.4-1` | `quay.io/frrouting/frr:10.4.4` | eBGP, forwarding, ICMP time exceeded |
| leaf0, leaf1 | linux | `afb-switch:10.4.4-1` | `quay.io/frrouting/frr:10.4.4` | eBGP, 4-way ECMP, tc on every port |
| gpu00 to gpu31 | linux | `afb-gpu:3.14.11-1` | `python:3.14.11-slim-trixie` | Emulated GPU and NIC: agent, tc on its NIC |

1. Container names are `clab-afb-<node>` (lab name `afb`).
2. afb-switch adds `iproute2-tc`, `tcpdump`, `ethtool` and `python3` (for the sampler) to the FRR Alpine image with `apk add --no-cache`.
3. afb-gpu adds `iproute2`, `tcpdump`, `ethtool` and `procps` with `apt-get install --no-install-recommends`.
4. Containerlab starts linux-kind nodes privileged by default (containerlab v0.83.0 source: `nodes/node_registry.go` `PrivilegedByDefault` returns true when a kind sets nothing, and the linux kind sets nothing). Phase 1 checks it.
5. Binds on every node: `../src:/afb/src:ro` and `../runs:/afb-run`. Switches also bind their FRR files as in Routing-Lab-as-Code.

### 3.3 Addressing

1. Loopbacks: spine s is 10.0.1.s/32. leaf0 is 10.0.2.1/32, leaf1 is 10.0.2.2/32.
2. Fabric links are /31. Spine side is even, leaf side is odd:

| Link | Leaf side | Spine side | Subnet |
|---|---|---|---|
| leaf0:eth1 to spine1:eth1 | 10.1.0.1/31 | 10.1.0.0/31 | 10.1.0.0/31 |
| leaf0:eth2 to spine2:eth1 | 10.1.0.3/31 | 10.1.0.2/31 | 10.1.0.2/31 |
| leaf0:eth3 to spine3:eth1 | 10.1.0.5/31 | 10.1.0.4/31 | 10.1.0.4/31 |
| leaf0:eth4 to spine4:eth1 | 10.1.0.7/31 | 10.1.0.6/31 | 10.1.0.6/31 |
| leaf1:eth1 to spine1:eth2 | 10.1.1.1/31 | 10.1.1.0/31 | 10.1.1.0/31 |
| leaf1:eth2 to spine2:eth2 | 10.1.1.3/31 | 10.1.1.2/31 | 10.1.1.2/31 |
| leaf1:eth3 to spine3:eth2 | 10.1.1.5/31 | 10.1.1.4/31 | 10.1.1.4/31 |
| leaf1:eth4 to spine4:eth2 | 10.1.1.7/31 | 10.1.1.6/31 | 10.1.1.6/31 |

3. GPU links are /31 per port (routed to the host, no L2 between GPUs). Rank = 2 × server + rail:

| Node | Rank | Server | Rail | eth1 (fabric) | Leaf port | eth2 (NVLink) | NVLink peer |
|---|---|---|---|---|---|---|---|
| gpu00 | 0 | 0 | 0 | 10.2.0.1/31 | leaf0 eth5 10.2.0.0/31 | 10.3.0.0/31 | gpu01 |
| gpu01 | 1 | 0 | 1 | 10.2.1.1/31 | leaf1 eth5 10.2.1.0/31 | 10.3.0.1/31 | gpu00 |
| gpu10 | 2 | 1 | 0 | 10.2.0.3/31 | leaf0 eth6 10.2.0.2/31 | 10.3.1.0/31 | gpu11 |
| gpu11 | 3 | 1 | 1 | 10.2.1.3/31 | leaf1 eth6 10.2.1.2/31 | 10.3.1.1/31 | gpu10 |
| gpu20 | 4 | 2 | 0 | 10.2.0.5/31 | leaf0 eth7 10.2.0.4/31 | 10.3.2.0/31 | gpu21 |
| gpu21 | 5 | 2 | 1 | 10.2.1.5/31 | leaf1 eth7 10.2.1.4/31 | 10.3.2.1/31 | gpu20 |
| gpu30 | 6 | 3 | 0 | 10.2.0.7/31 | leaf0 eth8 10.2.0.6/31 | 10.3.3.0/31 | gpu31 |
| gpu31 | 7 | 3 | 1 | 10.2.1.7/31 | leaf1 eth8 10.2.1.6/31 | 10.3.3.1/31 | gpu30 |

4. GPU routing: `10.2.0.0/16 via <leaf side address> dev eth1` for the fabric and the connected NVLink /31 on eth2. The Docker default route on eth0 stays, so management works and fabric traffic never uses it.
5. Management: containerlab network `afb-mgmt`, 172.20.31.0/24. It is used only by Docker and is never part of a measurement. 172.20.21.0/24 belongs to Routing-Lab-as-Code, so both labs can run side by side.
6. Spine identity from an address: an ICMP time exceeded from the leaf1 side comes from 10.1.1.(2(s minus 1)) and from the leaf0 side from 10.1.0.(2(s minus 1)), so spine = last octet / 2 + 1.

### 3.4 BGP

1. ASNs: spines 65000, leaf0 65001, leaf1 65002. Router IDs are the loopbacks.
2. Each leaf peers with the 4 spine-side addresses of its uplinks. Each spine peers with 10.1.0.(2s minus 1) and 10.1.1.(2s minus 1). No spine to spine and no leaf to leaf sessions.
3. Each leaf announces its loopback and its four GPU /31s with `network` statements (they exist as connected routes, so no import-check problem).
4. Full leaf0 config (`lab/configs/leaf0/frr.conf`, generated by `afb gen` from `lab/fabric.yaml`; leaf1 differs only in addresses, ASN 65002 and router ID):

```
frr version 10.4.4
frr defaults traditional
hostname leaf0
no ipv6 forwarding
!
interface lo
 ip address 10.0.2.1/32
!
interface eth1
 description to-spine1
 ip address 10.1.0.1/31
!
interface eth2
 description to-spine2
 ip address 10.1.0.3/31
!
interface eth3
 description to-spine3
 ip address 10.1.0.5/31
!
interface eth4
 description to-spine4
 ip address 10.1.0.7/31
!
interface eth5
 description to-gpu00
 ip address 10.2.0.0/31
!
interface eth6
 description to-gpu10
 ip address 10.2.0.2/31
!
interface eth7
 description to-gpu20
 ip address 10.2.0.4/31
!
interface eth8
 description to-gpu30
 ip address 10.2.0.6/31
!
router bgp 65001
 bgp router-id 10.0.2.1
 ! RFC 8212: without this FRR accepts and sends nothing on eBGP sessions.
 no bgp ebgp-requires-policy
 neighbor SPINES peer-group
 neighbor SPINES remote-as 65000
 neighbor SPINES timers 3 9
 neighbor 10.1.0.0 peer-group SPINES
 neighbor 10.1.0.2 peer-group SPINES
 neighbor 10.1.0.4 peer-group SPINES
 neighbor 10.1.0.6 peer-group SPINES
 !
 address-family ipv4 unicast
  network 10.0.2.1/32
  network 10.2.0.0/31
  network 10.2.0.2/31
  network 10.2.0.4/31
  network 10.2.0.6/31
  maximum-paths 4
 exit-address-family
!
```

5. Full spine1 config (spines 2 to 4 differ in loopback, interface addresses and neighbor addresses):

```
frr version 10.4.4
frr defaults traditional
hostname spine1
no ipv6 forwarding
!
interface lo
 ip address 10.0.1.1/32
!
interface eth1
 description to-leaf0
 ip address 10.1.0.0/31
!
interface eth2
 description to-leaf1
 ip address 10.1.1.0/31
!
router bgp 65000
 bgp router-id 10.0.1.1
 no bgp ebgp-requires-policy
 neighbor 10.1.0.1 remote-as 65001
 neighbor 10.1.0.1 timers 3 9
 neighbor 10.1.1.1 remote-as 65002
 neighbor 10.1.1.1 timers 3 9
 !
 address-family ipv4 unicast
  network 10.0.1.1/32
 exit-address-family
!
```

6. `lab/configs/<node>/daemons`: copy Routing-Lab-as-Code's file with `bgpd=yes` and `ospfd=no` (zebra, mgmtd and staticd always run). `lab/configs/<node>/vtysh.conf`: the single line `service integrated-vtysh-config`, which keeps vtysh stderr empty (see the header of Routing-Lab-as-Code `verify/frrjson.py`).
7. Expected state after convergence: every leaf has 4 established sessions, every spine 2. On leaf0, `show ip route 10.2.1.0/31 json` lists 4 next hops (10.1.0.0, 10.1.0.2, 10.1.0.4, 10.1.0.6). The kernel route on leaf0 (`ip route show 10.2.1.0/31`) has 4 `nexthop via` lines or one nexthop group with 4 members.

### 3.5 Hashing, sysctls and path probes

1. Sysctls set through containerlab `sysctls` on every switch:
   1. `net.ipv4.ip_forward: 1`
   2. `net.ipv4.fib_multipath_hash_policy: 1`
   3. `net.ipv4.icmp_ratelimit: 0` (otherwise spines answer about one probe per second per destination)
   4. `net.ipv4.icmp_errors_use_inbound_ifaddr: 1` (the time exceeded source is the interface the probe came in on, which names the spine and the link)
   5. `net.ipv4.conf.all.rp_filter: 0` and `net.ipv4.conf.default.rp_filter: 0`
   6. Leaves only, through the node's `exec` list rather than `sysctls`, because kernels before 6.11 (such as a CI runner's) lack it and a missing sysctl would stop the container from starting: `sh -c 'test -e /proc/sys/net/ipv4/fib_multipath_hash_seed && sysctl -w net.ipv4.fib_multipath_hash_seed=2026 || true'`. The seed is per network namespace in Linux 6.18 (`ipv4_net_table` in net/ipv4/sysctl_net_ipv4.c).
2. On every GPU: `net.ipv4.conf.all.rp_filter: 0`, `net.ipv4.conf.default.rp_filter: 0`.
3. Probe method (verified in a namespace mock-up on Linux 6.18 while writing this spec: probe path equals data path for 40 of 40 source ports, repeatable 40 of 40):
   1. Create the QP's UDP socket and bind it to (GPU fabric IP, source port).
   2. Set `IP_RECVERR` (11) to 1, `IP_TTL` to 2 and `IP_MTU_DISCOVER` (10) to 2.
   3. `sendto` an 8 byte payload `AFBPROBE` to (peer fabric IP, 4791).
   4. Wait up to 500 ms in `select`, then `recvmsg(512, 512, MSG_ERRQUEUE)`. The ancillary item at level IPPROTO_IP, type IP_RECVERR holds a `sock_extended_err` (16 bytes: errno u32, origin u8, type u8, code u8, pad u8, info u32, data u32) followed by the offender `sockaddr_in`. Origin must be 2 (ICMP), type 11, code 0. The offender address maps to a spine by Section 3.3 item 6.
   5. Set `IP_TTL` back to 64. The socket is now ready for data.
4. Probe map: `{(src_ip, dst_ip, sport): spine}`. It is valid until WSL restarts. Every run re-probes the source ports it will use and stores the map in `run.json`.
5. Source port selection modes:
   1. `random`: sport = 49152 + (seeded random integer modulo 16384), distinct per GPU.
   2. `aware`: for each cross-spine QP, draw 32 seeded candidates, probe each, then assign greedily in QP order so that no uplink of a leaf carries more than ceil(subflows from that leaf / 4) subflows. Deterministic for a given seed and probe map.
   3. `worst`: choose candidates so that all cross-spine QPs of a leaf land on the spine with the lowest number among those seen. Used only as a controlled collision case.
   4. `spray` (Phase 11): each QP gets a pool of 4 sockets, one per spine, from the probe map, and rotates per packet.

### 3.6 Queues and tc

1. Port classes and their qdiscs:

| Port class | Where | Rate | Control class 1:10 | Data class 1:20 |
|---|---|---|---|---|
| host NIC | gpu eth1 | R | pfifo limit 1000 | pfifo limit 10000 (no ECN, a NIC does not mark) |
| NVLink | gpu eth2 | 2 × R | pfifo limit 1000 | pfifo limit 10000 |
| switch downlink | leaf eth5 to eth8 | R | pfifo limit 1000 | per CC profile |
| switch uplink | leaf eth1 to eth4, spine eth1 and eth2 | R / O (O = oversubscription, default 1) | pfifo limit 1000 | per CC profile |

2. Exact batch for one port, here a leaf downlink with the `paper` profile at R = 100 Mbit/s. `afb tc apply` renders one batch per container and runs it as `docker exec -i clab-afb-<node> tc -batch -`. Before that it removes any old root with `docker exec -i clab-afb-<node> tc -force -batch -` fed one `qdisc del dev <if> root` line per port (a fresh veth answers "Cannot delete qdisc with handle of zero", which `-force` ignores):

```
qdisc add dev eth5 root handle 1: htb default 20 r2q 100
class add dev eth5 parent 1: classid 1:1 htb rate 100mbit ceil 100mbit burst 1600 cburst 1600 quantum 1600
class add dev eth5 parent 1:1 classid 1:10 htb rate 5mbit ceil 100mbit burst 1600 cburst 1600 quantum 1600 prio 0
class add dev eth5 parent 1:1 classid 1:20 htb rate 95mbit ceil 100mbit burst 1600 cburst 1600 quantum 1600 prio 1
qdisc add dev eth5 parent 1:10 handle 10: pfifo limit 1000
qdisc add dev eth5 parent 1:20 handle 20: red limit 1000000 min 5000 max 200000 avpkt 1082 burst 5 probability 0.01 bandwidth 100mbit ecn
filter add dev eth5 parent 1: protocol ip prio 1 u32 match ip tos 0xc0 0xfc flowid 1:10
```

3. The HTB lines, the filter and the bfifo variant were run on Linux 6.18 with iproute2 6.1.0 while writing this spec and loaded without error. The RED line could not be loaded there (that kernel lacks sch_red, so it is "not verified"); Microsoft's config-wsl for Hank's 6.18.58.1 kernel has `CONFIG_NET_SCH_RED=m`. Note that HTB minor ids are hexadecimal: `default 20` and `classid 1:20` both mean 0x20, so they agree.
4. Data class leaf qdisc per CC profile (Kmin, Kmax and limit in bytes, unchanged by scaling):

| Profile | Data class qdisc | Senders run DCQCN |
|---|---|---|
| nocc | `bfifo limit 1000000` | no |
| nocc-deep | `bfifo limit 6000000` | no |
| late | `red limit 1000000 min 750000 max 950000 avpkt 1082 burst 694 probability 0.01 bandwidth <R> ecn` | yes, paper timers |
| paper | `red limit 1000000 min 5000 max 200000 avpkt 1082 burst 5 probability 0.01 bandwidth <R> ecn` | yes, paper timers |
| tuned | `red limit 1000000 min 5000 max 50000 avpkt 1082 burst 5 probability 0.2 bandwidth <R> ecn` | yes, tuned timers |
| admission | same qdisc as tuned | yes, tuned timers, plus receiver credits |
| sweep-K | `red limit 12000000 min K max max(2K,200000) avpkt 1082 burst ceil(K/1082) probability 0.01 bandwidth <R> ecn` for K in 5000, 100000, 1000000, 5000000 | yes, paper timers |

5. Above `max` with `ecn` and without `harddrop`, Linux RED marks instead of dropping (tc-red man page: harddrop is what forces drops above max). Packets are dropped only when the real queue would pass `limit`. Non-ECT packets are dropped where ECT ones would be marked, which is why every data packet carries ECT(0).
6. Linux RED spaces marks with its count-based correction rather than marking each packet independently. This differs from a switch ASIC's per-packet coin flip; REPORT.md mentions it.
7. Counters read after every run (from `tc -s -j qdisc show`, parsed per qdisc by `parent`): `bytes`, `packets`, `drops`, `backlog`, `qlen`; for RED also `marked`, `early`, `pdrop` and `other` (JSON field names for RED xstats are not verified on the container iproute2; the parser falls back to the text form `marked N early N pdrop N other N`). `tc -j class show` printed text, not JSON, for HTB classes on iproute2 6.1.0, so nothing parses class JSON.
8. Validity rule: a run is invalid if any host NIC or NVLink qdisc reports drops, because then the loss happened inside our emulated NIC, not in the fabric.

### 3.7 Packet formats

1. IP and UDP settings on every RoCEv2 packet the agent sends:
   1. Unconnected UDP socket bound to (local IP, source port); `IP_MTU_DISCOVER` = 2 (IP_PMTUDISC_DO). Linux `include/net/ip.h` `ip_select_ident_segs` (same logic in v6.6 and v6.18) then sets IP ID to 0 for DF packets on unconnected sockets, so the sender knows every ICRC-covered header byte in advance. Checked on the wire while writing this spec: unconnected socket sent ID 0x0000 with DF, a connected socket sent 0xd123.
   2. `SO_NO_CHECK` (option 11 at SOL_SOCKET) = 1, so the UDP checksum is 0 as on RoCE NICs (checked on the wire: 0x0000).
   3. `IP_TOS` = 0x6A for data (DSCP 26, ECT(0)) and 0xC0 for control (DSCP 48, not ECT). Checked: the receiver's `IP_RECVTOS` ancillary byte read 0x6a.
   4. Destination UDP port 4791 always. Source port per Section 3.5.
2. Byte layouts (network byte order unless stated; checked with Wireshark 4.2.2 field names and scapy 2.8.0 `scapy.contrib.roce.BTH`):

| Header | Bytes | Fields |
|---|---|---|
| BTH | 12 | OpCode u8; byte 1 = SE bit 7, M bit 6, PadCnt bits 5 and 4, TVer bits 3 to 0 (all 0); P_Key u16 = 0xFFFF; byte 4 = FECN bit 7, BECN bit 6, reserved 6 bits; DestQP u24; byte 8 = AckReq bit 7, reserved 7 bits; PSN u24 |
| RETH | 16 | VA u64, R_Key u32, DMA length u32 |
| ImmDt | 4 | u32 |
| AETH | 4 | Syndrome u8, MSN u24 |
| CNP body | 16 | zero bytes |
| ICRC | 4 | CRC32, sent little-endian |

3. Opcodes used and frame sizes on the wire (Ethernet 14 + IPv4 20 + UDP 8 = 42 bytes of outer headers):

| Use | OpCode | Extension headers | Payload | Frame bytes | Wireshark 4.2.2 showed (sandbox) |
|---|---|---|---|---|---|
| First packet of a write | 0x06 WRITE_FIRST | RETH | 1024 | 1098 | RC RDMA Write First |
| Middle packets | 0x07 WRITE_MIDDLE | none | 1024 | 1082 | RC RDMA Write Middle |
| Last packet, no completion data | 0x08 WRITE_LAST | none | 1 to 1024 | up to 1082 | RC RDMA Write Last |
| Last packet of a step message | 0x09 WRITE_LAST_IMM | ImmDt | 1 to 1024 | up to 1086 | RC RDMA Write Last Immediate |
| Single packet write | 0x0A WRITE_ONLY | RETH | up to 1024 | up to 1098 | RC RDMA Write Only |
| Request to send and credit grant | 0x0B WRITE_ONLY_IMM | RETH (DMA length 0), ImmDt | 0 | 78 | RC RDMA Write Only Immediate |
| ACK and NAK | 0x11 ACKNOWLEDGE | AETH | 0 | 62 | RC Acknowledge, NAK as [PSN Sequence Error] |
| CNP | 0x81 | 16 byte body | 0 | 74 | Unknown OpCode (opcode field 129) |

4. ACK syndrome 0x1F (ACK, credit count invalid). NAK syndrome 0x60 (PSN sequence error). The NAK's PSN field carries the expected PSN.
5. CNP: DestQP is the requester QP to slow down, BECN = 1, PSN 0, DSCP 48. Wireshark 4.2.2 does not name opcode 0x81 and stops dissecting there; 4.6.4 (Hank's version) is not verified. Checks therefore match CNPs by `infiniband.bth.opcode == 129` and never by name.
6. ICRC (CRC32 as in zlib, initial value 0, appended with `struct.pack("<I", crc)`) is computed over, in order:
   1. 8 bytes of 0xFF (the masked LRH placeholder of RoCEv2),
   2. the IPv4 header with TOS byte, TTL and header checksum replaced by 0xFF, 0xFF, 0xFFFF,
   3. the UDP header with checksum replaced by 0xFFFF,
   4. the BTH with byte 4 (FECN, BECN, reserved) replaced by 0xFF,
   5. every following byte up to the ICRC.
   Checked while writing this spec: this matches scapy 2.8.0's BTH ICRC for opcodes 0x06, 0x07, 0x09, 0x11, 0x0A, 0x0B and 0x81, and Wireshark shows the same value in `infiniband.invariant.crc`.
7. The receiver rebuilds the IPv4 and UDP headers from (source address, destination address, payload length) with ID 0 and DF, because a UDP socket does not expose the IP header. A mismatch counts as `icrc_errors` and the packet is dropped.
8. QP numbers: `qpn = 0x100000 | (local_rank << 12) | (peer_rank << 8) | q`, with q from 0 to 255. QPN 0 and 1 are never used. The responder's QPN for the same pair is the same formula with the ranks swapped.
9. ImmDt on WRITE_LAST_IMM encodes `(iteration << 12) | (step << 4) | q`, so the receiver can check it got the message it expected.
10. RETH: VA = step × 2^32 + q × 2^24 + byte offset of the message in the step buffer, R_Key = 0xAFB00000 | local_rank, DMA length = message bytes.

### 3.8 Software components

```
 host (WSL Ubuntu)                                   containers
 +-----------------------------+    docker exec     +----------------------------------+
 | afb CLI (Python 3.14, uv)   |------------------->| gpuXY: afb.agent (stdlib only)   |
 |  gen, tc, probe, run, sim,  |                    |  QP sockets, rx socket :4791     |
 |  report, checks             |                    |  transport, DCQCN, collectives   |
 +-------------+---------------+                    +----------------+-----------------+
               | writes job.json, reads results                      | writes rank results
               v                                                     v
        runs/<run_id>/  <== bind mount ==>  /afb-run/<run_id>/  (also on switches)
               ^                                                     ^
               |                                                     | writes queue samples
 +-------------+---------------+                    +----------------+-----------------+
 | build/afbsim (C11)          |                    | leafX, spineY: FRR, tc,          |
 |  reads sim/<scenario>.txt   |                    |  afb.sampler (stdlib, python3)   |
 +-----------------------------+                    +----------------------------------+
```

1. `afb.lab`: generators (`lab/fabric.yaml` to clab topology and FRR files), tc rendering and apply, FRR JSON helpers copied from Routing-Lab-as-Code, interface and qdisc counter collection.
2. `afb.wire`: pure encode and decode of the headers in Section 3.7 and the ICRC. No sockets.
3. `afb.transport`: requester and responder state machines (Section 3.9), pure logic driven by events with explicit timestamps, so unit tests run without sockets.
4. `afb.dcqcn`: RP and NP state machines (Section 3.10), pure.
5. `afb.agent`: the only module with sockets. One process per GPU, single-threaded, a `selectors` loop over the rx socket and the QP sockets.
6. `afb.collectives`: the schedule generator. `schedule(spec, ranks) -> list[Transfer]`, where a `Transfer` has id, src rank, dst rank, bytes, qp index, dependency ids, iteration and step. Used by the agent and exported to the simulator.
7. `afb.orchestrate`: writes job files, applies tc profiles, starts samplers and agents, waits, collects counters, validates the run, writes `run.json`.
8. `afb.kpi`: roofline, JCT, ratio, busbw, MMR, JFI, convergence time, spread statistics. Pure.
9. `afb.pcap`: RoCEv2 decoding on top of netsniff (`netsniff.capture.pcap.read_pcap`, `netsniff.decode.decode_frame`, then `afb.wire` on `DecodedPacket.payload` when the UDP destination port is 4791).
10. `afb.sim`: exports scenarios to the simulator text format and parses its output.
11. `afb.checks`: one module per phase, `python -m afb.checks pN`, printing in the Routing-Lab-as-Code `verify/report.py` console style.
12. `sim/`: the C simulator (Section 3.11).

### 3.9 Transport behavior

1. Requester, per QP:
   1. State: `next_psn`, `acked_psn` (all PSNs below it are acknowledged), message queue, `last_progress_ns`, pacing time `next_tx_ns`, retransmit counters.
   2. Message sizes are multiples of 4 bytes, so PadCnt is always 0 (the suite only uses powers of two). A message of M bytes becomes ceil(M/1024) packets: WRITE_FIRST (with RETH), WRITE_MIDDLE, then WRITE_LAST_IMM; a one-packet message is a single WRITE_ONLY (step messages are never that small in this suite). WRITE_LAST (0x08) is sent only by the Phase 3 emitter.
   3. AckReq is set on every packet whose PSN is a multiple of 32 and on the last packet of each message.
   4. On ACK with MSN m and PSN p: `acked_psn = max(acked_psn, p + 1)`, update `last_progress_ns`.
   5. On NAK with PSN e and e < `next_psn`: count `naks_rx`, add `next_psn minus e` to `retx_packets`, set `next_psn = e` (Go-Back-N). Ignore duplicate NAKs for the same e.
   6. RTO: if `acked_psn < next_psn` and nothing advanced `acked_psn` for RTO (100 ms at 100 Mbit/s, scaled), rewind `next_psn = acked_psn`, count `rto_events`.
   7. At most 4096 unacknowledged packets per QP.
2. Responder, per QP:
   1. State: `expected_psn`, `nak_sent_for` (the e of the last NAK, or none), `msn`, per-message byte count.
   2. PSN equal to expected: accept, `expected_psn += 1`; when the packet had AckReq, send ACK with PSN = this PSN.
   3. PSN greater than expected: drop, count `ooo_drops`; if `nak_sent_for` is not `expected_psn`, send one NAK and set it.
   4. PSN less than expected: drop, count `dup_drops`, and send an ACK for `expected_psn minus 1` (so a requester that rewound too far learns quickly).
   5. On WRITE_LAST_IMM accepted: the message is complete; check ImmDt; signal completion to the collective layer.
3. Pacing: after sending a frame of b bytes at time t, `next_tx_ns = max(next_tx_ns, t) + b × 8 × 10^9 / RC`. If the loop is late, a QP may send back to back until it catches up, but `next_tx_ns` is never allowed to fall more than 8 frame times behind `now`, so a stall never turns into a large burst.
4. Socket buffers: rx socket `SO_RCVBUFFORCE` 8 MiB; each QP socket `SO_SNDBUFFORCE` 128 KiB. The host NIC qdisc limits (Section 3.6) are larger than what all sockets can hold, so the NIC queue never drops.
5. Loop health: the agent records the largest gap between loop wake-ups while it had a packet due (`max_loop_lag_ns`). A run is invalid if any agent's lag exceeds 5 ms.
6. Receive counters from the kernel: before and after each run the orchestrator reads `UdpRcvbufErrors` and `UdpSndbufErrors` from `/proc/net/snmp` inside every GPU (that file is per network namespace). Any increase makes the run invalid.

7. Control QPs. RTS and grant packets (admission) use QP index 253, the Phase 11 selective requests use 254 and incast tokens use 255, each with its own PSN counter. Control packets set AckReq 0, are never acknowledged or retransmitted, and travel in the strict-priority control class, which must never drop (a validity gate in Phase 6). Data QPs use indexes 0 to 15.

### 3.10 DCQCN implementation contract

1. Profiles are stored in reference units (rates in bit/s at R_ref = 40 Gbps, times in ns at R_ref) and scaled by `s = R_lab / R_ref` when loaded: times divided by s, R_AI, R_HAI and the minimum rate multiplied by s, bytes and probabilities unchanged.
2. Reference profiles:

| Field | paper | tuned | late |
|---|---|---|---|
| g | 1/256 | 1/16 | 1/256 |
| K (alpha timer) | 55,000 ns | 1,000 ns | 55,000 ns |
| T (increase timer) | 55,000 ns | 13,750 ns | 55,000 ns |
| BC (byte counter) | 10,000,000 bytes | 10,000,000 bytes | 10,000,000 bytes |
| F | 5 | 5 | 5 |
| R_AI | 40 Mbit/s | 400 Mbit/s | 40 Mbit/s |
| R_HAI | 400 Mbit/s | 4 Gbit/s | 400 Mbit/s |
| CNP interval N | 50,000 ns | 10,000 ns | 50,000 ns |
| Minimum rate | 1 Mbit/s | 1 Mbit/s | 1 Mbit/s |
| Initial alpha | 1.0 | 1.0 | 1.0 |

   The tuned profile is the best of the candidates swept in the Python prototype for this spec (Section 2.5 item 4). It is a lab tuning for short collective bursts, not a vendor default; for comparison, NVIDIA's firmware defaults use a 1 µs alpha update period and a 4 µs minimum time between CNPs (DOCA DCQCN parameters page).
3. RP state per QP: `rc`, `rt`, `alpha`, `t_count`, `b_count`, `bytes_since`, `last_cnp_ns` (none before the first CNP), `next_k_ns`, `next_t_ns`.
4. Before the first CNP the QP sends at line rate and no timer runs (QCN behavior).
5. `advance(now_ns)`: while the earlier of `next_k_ns` and `next_t_ns` is strictly less than `now_ns`, apply that expiry (K: `alpha *= 1 minus g`, `next_k_ns += K`; T: increase event of kind timer, `next_t_ns += T`). If both expire at the same instant, apply K first.
6. `on_cnp(now_ns)`: call `advance(now_ns)` first. Then `rt = rc`, `rc = max(rc × (1 minus alpha/2), min_rate)`, `alpha = (1 minus g) × alpha + g`, `t_count = b_count = 0`, `bytes_since = 0`, `next_k_ns = now_ns + K`, `next_t_ns = now_ns + T`. A timer due exactly at `now_ns` is therefore cancelled by the CNP.
7. `on_sent(nbytes, now_ns)`: call `advance(now_ns)`, then `bytes_since += nbytes`; each time it reaches BC, subtract BC and apply an increase event of kind byte counter.
8. Increase event: increment `t_count` or `b_count`. If both are below F: fast recovery. Else if both are above F: hyper increase with `rt = min(line, rt + (min(t_count, b_count) minus F) × R_HAI)`. Otherwise: additive `rt = min(line, rt + R_AI)`. In every case then `rc = min(line, (rt + rc)/2)`.
9. NP per responder QP: on a CE-marked data packet at `now_ns`, if no CNP was ever sent or `now_ns minus last_cnp_sent_ns >= N`, send a CNP and set `last_cnp_sent_ns = now_ns`.
10. Golden trace: `tests/golden/dcqcn_trace.json` holds the Phase 5 hand trace (paper profile at 100 Mbit/s: an event list of CNPs and query times with the expected `(rc, rt, alpha, t_count)` after each event). The Python module and the C simulator must both reproduce it to a relative error below 1e-12. Both use IEEE doubles in the order of operations written above. The tuned profile and the byte counter path are covered by the eager reference comparison in Phase 5.
11. Receiver-driven admission (profile `admission`): before a message, the requester sends an RTS (WRITE_ONLY_IMM on control QP 253, DSCP 48) with ImmDt = (data QP index << 24) | message packets. The responder side of the target keeps at most W = 64 granted but unreceived packets across all its incoming QPs and grants in rounds of 16 packets, round robin across QPs with demand, by WRITE_ONLY_IMM on control QP 253 with ImmDt = (data QP index << 24) | new PSN limit (24 bits, the PSN space). The requester never sends a PSN at or above its limit. DCQCN still runs underneath.

### 3.11 PFC simulator model

1. One C11 binary, `build/afbsim`, integer picosecond clock, a binary heap of events ordered by (time, sequence number), and seeded xorshift64* generators, one per purpose (RED marking, source port choice, start jitter), each seeded from the run seed and the purpose name.
2. Nodes are hosts and switches. Every link is two directed ports. A port has a rate, a propagation delay, and two egress classes served in strict priority: control (ACK, NAK, CNP, RTS, grant, and PAUSE frames) above data.
3. Switch data class per egress port: instantaneous byte queue, RED marking with the profile's Kmin, Kmax and Pmax at enqueue, tail drop at the byte limit unless PFC is on.
4. PFC, when on, for the data class:
   1. Each ingress port counts bytes received on it that are still inside the switch (until their last bit leaves an egress port).
   2. When an arrival makes that count greater than Xoff, the switch queues a 64 byte PAUSE with full quanta (65535 × 512 bit times) on the reverse port, ahead of all other traffic but after the frame already being sent.
   3. While the count stays at or above Xon, the PAUSE is refreshed when half the quanta time has passed.
   4. When a departure makes the count at most Xon, the switch sends a zero-quanta PAUSE (XON). XON frames are not counted as PAUSE frames (draft Section 7.2).
   5. A paused upstream port finishes the frame it is sending and starts no new data frame until the pause expires or an XON arrives. Control frames are never paused.
5. Headroom bound derivation for this model: after the arrival that crosses Xoff, the switch may wait one MTU for the reverse port, sends 64 bytes, the PAUSE travels d, and the upstream finishes at most one MTU, while C × d bytes were already on the forward wire. So at most C × d + MTU + 64 + C × d + MTU bytes arrive after the crossing: H = 2Cd + 2 × MTU + 64.
6. Hosts implement the same requester, responder, DCQCN and admission logic as Sections 3.9 and 3.10, including Go-Back-N. Host stack latency is a parameter, `host_ctrl_latency_ps`, added before a host sends any control packet; Phase 9 sets it from the emulator's measured CNP response time.
7. Paths are explicit: every QP lists its switch egress ports forward and reverse, exported from the probe map of a real run (for cross-validation) or drawn from a seeded uniform choice of spine (for 40 Gbps what-if runs).
8. Built-in self tests, run by `build/afbsim --selftest <name>` (expected values computed by hand while writing this spec):
   1. `pfc_single_link`: one upstream sending back to back at 100 Mbit/s from t = 0, d = 10 µs, 1082 byte frames, no traffic in the reverse direction (so a PAUSE starts serializing immediately), Xoff 10,820 bytes, Xon 5,410 bytes, switch egress blocked until 2,000 µs and then draining at 100 Mbit/s. Expected exactly: XOFF sent at 962,160,000 ps; PAUSE reaches the upstream at 977,280,000 ps; the upstream sends 12 frames before stopping; peak ingress count 12,984 bytes (overshoot 2,164, below the 2,478 byte bound); XON sent at 2,605,920,000 ps; upstream resumes at 2,621,040,000 ps. With buffer 12,984 bytes there are 0 drops; with 12,983 bytes exactly 1 drop.
   2. `pfc_incast_2to1`: two hosts at 100 Mbit/s into one 100 Mbit/s egress, PFC on, Xoff 20,000, Xon 10,000, ample headroom, 2 s. Expected: each sender 50.0% ± 1% of line rate, 0 drops, each upstream paused 50% ± 3% of the time, PAUSE count greater than 0.
   3. `pfc_parking_lot`: the DCQCN paper Figure 3 shape at 40 Gbps: H1, H2 and H3 into switch S1, S1 into switch S2, H4 directly into S2, S2 into receiver R, PFC on everywhere, no DCQCN, 20 ms. Expected: H4 at 50% ± 5% of line rate (the paper measured about 20 of 40 Gbps), H1 to H3 at 16.7% ± 5% each, 0 drops.
   4. `headroom_bound`: 1,000 seeded runs with d from 1 to 50 µs, random phase and random reverse traffic. Expected: overshoot never above 2Cd + 2 × MTU + 64 and at least once at or above 2Cd.
   5. `dcqcn_golden`: reads `tests/golden/dcqcn_trace.txt` and reproduces every row to 1e-12 relative.
9. Input format (`sim/<scenario>.txt`, written by `afb sim export`), one record per line, `#` starts a comment:

```
afbsim 1
param seed 1
param duration_ps 0
param host_ctrl_latency_ps 500000000
node host gpu00
node switch leaf0
link leaf0 eth5 gpu00 eth1 rate_bps 100000000 prop_ps 10000000
port leaf0 eth5 limit 1000000 red 5000 200000 0.01 pfc 0 xoff 0 xon 0
dcqcn enabled 1 g 0.00390625 k_ps 22000000000 t_ps 22000000000 bc 10000000 f 5 rai_bps 100000 rhai_bps 1000000 cnp_ps 20000000000 min_bps 2500 alpha0 1
qp 1053184 src gpu01 dst gpu10 path leaf1:eth2,spine2:eth1,leaf0:eth6 rpath leaf0:eth2,spine2:eth2,leaf1:eth5
transfer 17 qp 1053184 bytes 524288 deps 9,12 compute_ps 0
end
```

   The `qp` value is the Section 3.7 QPN: gpu01 is rank 1 and gpu10 rank 2, so `0x100000 | (1 << 12) | (2 << 8) | 0` = 1053184.
10. Output: JSON lines on stdout. `{"type":"transfer","id":17,"start_ps":...,"end_ps":...}` per transfer, `{"type":"port","node":"leaf0","port":"eth5","tx_bytes":...,"drops":...,"marks":...,"pause_tx":...,"pause_rx":...,"paused_ps":...,"max_backlog":...}` per port, and one final `{"type":"summary",...}` with event count and wall time.

### 3.12 Files and formats

1. `lab/fabric.yaml` is the single source of truth for nodes, ranks, addresses, links, rates and ASNs. `afb gen` writes `lab/afb.clab.yml` and `lab/configs/<node>/{frr.conf,daemons,vtysh.conf}` from it. Generated files are committed, and `make check-gen` fails if regenerating changes them.
2. `scenarios/<id>.yaml`: `collective` (ring_allreduce, alltoall, incast, converge), `order` (rail or flat, rings only), `bytes`, `senders` and `target` (incast), `iterations`, `warmup`, `compute_ms`, `cc_profile`, `sport_mode` (random, aware, worst, spray), `qps_per_flow`, `oversub`, `seeds` (list), and `rate_bps` (optional; default from calibration).
3. `runs/<run_id>/job.json`, written by the orchestrator: run id, seed, `t_start_ns` (CLOCK_MONOTONIC, 2 s in the future), rate, scaled DCQCN profile, rank table with IPs, the full transfer list, the QP table with source ports, and `host_uid`, `host_gid` for chown.
4. `runs/<run_id>/rank<r>.json`, written by agent r: per iteration start and end ns, per QP counters (`tx_packets`, `tx_bytes`, `retx_packets`, `naks_rx`, `cnps_rx`, `rto_events`, `rate_samples` every 10 ms), per responder counters (`rx_packets`, `ce_seen`, `cnps_sent`, `ooo_drops`, `dup_drops`, `icrc_errors`), `max_loop_lag_ns`, and `errors` (a list, empty on success).
5. `runs/<run_id>/queues-<node>.csv`, written by the sampler: `t_ns,dev,class,backlog_bytes,qlen,drops,marked`.
6. `runs/<run_id>/run.json`, written by the orchestrator: scenario, seed, git commit, tool versions, probe map, tc stats before and after, `/proc/net/snmp` deltas, host CPU idle fraction, validity verdict with reasons, and computed KPIs with their labels.
7. Run id format: `<scenario>-s<seed>-<YYYYmmddTHHMMSS>`. `make rerun RUN=<id>` reads `run.json` and runs the same scenario and seed again.

## 4 Repo layout and pinned versions

### 4.1 Layout

```
AI-Fabric-Bench/
  README.md                 what it is, how to run, real/emulated/simulated table
  REPORT.md                 generated by make report, committed
  LICENSE                   MIT
  Makefile
  pyproject.toml            package "afb", Python 3.14, pinned deps
  uv.lock
  .python-version           3.14.11
  .gitignore                Section 8
  CLAUDE.md                 Section 8, never committed
  .github/workflows/ci.yml  Section 7
  images/
    switch/Dockerfile
    gpu/Dockerfile
    images.lock             base image digests recorded by make images
  lab/
    fabric.yaml             single source of truth for the topology
    afb.clab.yml            generated
    configs/<node>/         frr.conf, daemons, vtysh.conf, generated
  scenarios/                one YAML per scenario, plus suite.yaml
  src/afb/
    cli.py                  entry point "afb"
    lab/                    gen.py, tc.py, frrjson.py (copied), counters.py, probe.py
    wire/                   bth.py, icrc.py
    transport/              requester.py, responder.py
    dcqcn/                  profiles.py, rp.py, np.py, admission.py
    collectives/            schedule.py
    agent/                  __main__.py, loop.py, sockets.py, calib.py
    sampler/                __main__.py
    orchestrate/            run.py, validate.py
    kpi/                    roofline.py, metrics.py, fluid.py, stats.py
    pcap/                   roce.py
    sim/                    export.py, parse.py
    checks/                 __main__.py, report.py (copied), p0.py to p11.py
    report/                 build.py, plots.py
  sim/
    src/                    main.c, heap.c/.h, net.c/.h, host.c/.h, dcqcn.c/.h, pfc.c/.h, io.c/.h, selftest.c
  tests/
    unit/                   no Docker, no lab
    lab/                    marked "lab", need a deployed fabric
    golden/                 dcqcn_trace.json, dcqcn_trace.txt, roce_frames.pcap, roce_frames.tshark.tsv, tc_leaf0_paper_100m.txt
  docs/
    decisions.md            Section 2.9 copied and kept current
  runs/                     gitignored except .gitkeep
  build/                    gitignored
```

### 4.2 Pinned versions

All entries checked on 2026-12-24 unless a row says otherwise.

| Component | Pinned version | Where it is pinned | Source |
|---|---|---|---|
| Containerlab | v0.83.0 (commit fb20edd45b648cf6ae17aa2d90e5f30450bd43a1) | Phase 0 check, CI install step | https://github.com/srl-labs/containerlab/releases/tag/v0.83.0 |
| FRR image | quay.io/frrouting/frr:10.4.4 | images/switch/Dockerfile | Tag used by Hank's Routing-Lab-as-Code `routing-lab.clab.yml` (commit 5c5ff3c); FRR git tag frr-10.4.4: https://github.com/FRRouting/frr/releases/tag/frr-10.4.4. Pulled by Hank on 2026-12-24: digest `sha256:a066f5b1489c198b599dd10613f463ecb4f7c6b93098b765a6bdb0ab0b4be983` |
| Python base image | python:3.14.11-slim-trixie | images/gpu/Dockerfile | https://github.com/docker-library/official-images/blob/master/library/python (official-images commit 723167319baf7a458ee8117c35f842f681693a7a); pulled by Hank on 2026-12-24: digest `sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0` |
| Host Python | 3.14.11 | .python-version, `uv python install 3.14.11` | https://github.com/docker-library/python/blob/master/versions.json |
| uv | 0.14.0 (PyPI upload 2026-12-17) | Phase 0 check, CI setup-uv input | https://pypi.org/project/uv/0.14.0/ |
| PyYAML | 6.0.5 | pyproject.toml | https://pypi.org/project/PyYAML/6.0.5/ |
| matplotlib | 3.11.2 | pyproject.toml | https://pypi.org/project/matplotlib/3.11.2/ |
| netsniff (Packet_Analyzer) | commit 31338fe12e6c1ae120f999960ee963fcd5cd0b67 | pyproject.toml git dependency | https://github.com/hanksqt/Packet_Analyzer |
| scapy | 2.8.0 (tests only) | pyproject.toml dev group | https://pypi.org/project/scapy/2.8.0/ |
| pytest | 9.2.0 | dev group | https://pypi.org/project/pytest/9.2.0/ |
| pytest-timeout | 2.4.0 | dev group | https://pypi.org/project/pytest-timeout/2.4.0/ |
| ruff | 0.17.8 | dev group | https://pypi.org/project/ruff/0.17.8/ |
| mypy | 2.5.0 | dev group | https://pypi.org/project/mypy/2.5.0/ |
| TShark | 4.6.4 (Ubuntu 26.04 package `4.6.4-1`, installed on Hank's machine on 2026-12-24; the CI runner gets the same package). The spec sandbox used 4.2.2 on Ubuntu 24.04 | Phase 0 check, CI apt step | https://packages.ubuntu.com/resolute/tshark |
| actions/checkout | v7.0.1, SHA 3d3c42e5aac5ba805825da76410c181273ba90b1 | ci.yml | https://github.com/actions/checkout/releases/tag/v7.0.1 |
| astral-sh/setup-uv | v10.4.2, SHA 36300bab3f61b84e19f32b6bd26b7897f3c7e951 | ci.yml | https://github.com/astral-sh/setup-uv/releases/tag/v10.4.2 |
| actions/upload-artifact | v7.0.2, SHA cf430e030ddbb5b0abf93d22962f4752f3646cd9 | ci.yml | https://github.com/actions/upload-artifact/releases/tag/v7.0.2 |
| CI runner | ubuntu-26.04 (Ubuntu 26.04.1 LTS, image 20261214.36.1, kernel 7.0; also what `ubuntu-latest` points to). Same Ubuntu release as Hank's WSL distro | ci.yml | https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2604-Readme.md |
| WSL kernel | Hank's `6.18.58.1-1` (WSL 3.0.5.0, from `wsl --version`); config reference linux-msft-wsl-6.18.58.1, arch/x86/configs/config-wsl | Recorded, not pinned (WSL updates it); Phase 0 reads the live /proc/config.gz | https://github.com/microsoft/WSL2-Linux-Kernel |
| IETF draft | draft-calabria-bpm-ai-fabric-training-bench-00 (2026-10-30) | KPI definitions | https://datatracker.ietf.org/doc/draft-calabria-bpm-ai-fabric-training-bench/ |
| Ultra Ethernet spec | 1.0.3 (2026-07-16) | Background only | https://ultraethernet.org/ |

1. Things recorded, not pinned, because they come from Hank's machine (values seen on 2026-12-24 in brackets): Ubuntu release (26.04.1 LTS), Docker Engine version (29.10.2), the container images' iproute2 and Alpine python3 versions, gcc version (15.2.0), WSL kernel version (`6.18.58.1-1` on 2026-12-24). Phase 0 and Phase 1 write them to `runs/machine.json` and `images/images.lock`, and every `run.json` copies them.
2. Newer versions that exist and were deliberately not chosen: FRR 10.4.5 and 10.7.1 (D24).
3. pyproject.toml shape (Claude Code writes the file; these values are fixed):
   1. `[project] name = "afb"`, `requires-python = ">=3.14,<3.15"`, `dependencies = ["pyyaml==6.0.5", "matplotlib==3.11.2", "netsniff @ git+https://github.com/hanksqt/Packet_Analyzer@31338fe12e6c1ae120f999960ee963fcd5cd0b67"]`.
   2. `[project.scripts] afb = "afb.cli:main"`.
   3. `[dependency-groups] dev = ["pytest==9.2.0", "pytest-timeout==2.4.0", "ruff==0.17.8", "mypy==2.5.0", "scapy==2.8.0"]`.
   4. `[tool.pytest.ini_options] markers = ["lab: needs a deployed fabric"]`, `addopts = "-m 'not lab'"`, `timeout = 120`.
   5. `[tool.ruff] line-length = 100`, `target-version = "py314"`. `[tool.mypy] strict = true` for `src/afb`.
   6. `afb.agent`, `afb.sampler` and everything they import from `afb` (wire, transport, dcqcn, collectives) use only the standard library. The sampler also runs on the Alpine python3 inside afb-switch, so it avoids syntax newer than Python 3.10. A unit test enforces both by parsing imports with `ast`.

## 5 Phases

Common rules for every phase:

1. Start by applying Section 0.
2. Write the failing test or check first where the phase has logic to test, then the code.
3. Every check prints one line per item, `PASS <id>: <detail>`, `FAIL <id>: <detail>` or `INFO <id>: <detail>` (INFO is never counted), then a last line `check-pN: PASS (k/k)` or `check-pN: FAIL (j/k)`. Exit code 0 on pass, 1 on any FAIL, 2 when the lab is not deployed (the Routing-Lab-as-Code `LabNotReady` convention). Values in angle brackets in the expected outputs below vary by machine.
4. `make check-all` runs every check from p0 to the highest phase that has a check module.
5. Any step that needs sudo, a password or `gh auth login` stops, prints the exact command for Hank, and waits.

### Phase 0: Machine facts, repo and tooling

1. Goal: know what the laptop can do, create the repo with the working rules in place, and have `make check-p0` prove it.
2. Depends on: nothing.
3. Files: `.gitignore`, `CLAUDE.md`, `LICENSE`, `Makefile`, `pyproject.toml`, `.python-version`, `src/afb/__init__.py`, `src/afb/cli.py`, `src/afb/checks/{__main__.py,report.py,p0.py}`, `tests/unit/test_checks_report.py`, `.github/workflows/ci.yml` (unit job only), `runs/.gitkeep`.
4. Steps:
   1. The GitHub repo hanksqt/AI-Fabric-Bench already exists and is empty (no commits on 2026-12-24). Hank clones it to `~/code/AI-Fabric-Bench` and puts this file there before starting Claude Code. If the folder is not a git clone yet, make it one first:
      ```
      git config --global init.defaultBranch main
      mkdir -p ~/code && cd ~/code
      git clone https://github.com/hanksqt/AI-Fabric-Bench.git
      cd AI-Fabric-Bench
      git symbolic-ref HEAD refs/heads/main
      ```
      Put the rules in place before anything else.
      Write `.gitignore` with exactly this content (the same text as Section 8.2):
      ```
      # local only, never committed
      CLAUDE.md
      .claude/

      # python
      __pycache__/
      *.py[cod]
      .venv/
      .pytest_cache/
      .mypy_cache/
      .ruff_cache/

      # build output and lab runtime
      build/
      runs/*
      !runs/.gitkeep
      clab-*/
      .clab/
      *.log

      # captures (golden test captures are tracked)
      *.pcap
      *.pcapng
      !tests/golden/*.pcap

      # editors and OS
      .vscode/
      .idea/
      *.swp
      .DS_Store
      Thumbs.db
      ```
      Write `CLAUDE.md` with exactly this content (the same text as Section 8.1):
      ```
      # AI-Fabric-Bench: notes for Claude Code

      This file is local only. It is in .gitignore and must never be committed or pushed.
      PROJECT_SPEC.md is the source of truth. Read it before working.

      ## Skill rule (apply every session)
      1. At the start of every phase, check the list of available skills, load every
         skill that fits the work, and follow it.
      2. Check again whenever the kind of work changes: planning, writing code,
         testing, debugging, reviewing, checking that it works, writing docs.
      3. If two skills overlap, use the more specific one.
      4. Never wait for Hank to name a skill, and never ask whether to use one.
      5. Skills shape how the work is done. They never override the spec's decisions,
         versions, working rules or check outputs. If they conflict, follow the spec
         and say what was skipped in the commit message.

      ## Working rules
      1. Build phases in order (PROJECT_SPEC.md Section 5). A phase is done only when
         make check-pN prints the expected output. Run make check-all before the next.
      2. Stop and wait only for sudo, a password, or gh auth login. Ask before
         creating any git tag or GitHub release. Do everything else without asking.
      3. Never commit CLAUDE.md, runs/ contents, build/, .venv/, or captures other
         than tests/golden/*.pcap.
      4. CI runs on free GitHub runners with no API key and no secrets.
      5. Containerlab runs without sudo here (clab_admins). Use make deploy and
         make destroy. Only CI uses sudo containerlab.
      6. Every number in REPORT.md comes from runs/*/run.json and carries [REAL],
         [EMULATED] or [SIMULATED]. Never type a result by hand.
      7. afb.agent, afb.sampler and what they import use only the Python standard
         library. The sampler must also run on Python 3.10.
      8. Never tune code toward a number the spec marks as predicted. Report the gap.
      9. Commit messages: "phaseN: what changed". Small commits.

      ## Map
      lab/fabric.yaml          topology source of truth (make gen)
      src/afb/wire             RoCEv2 headers and ICRC
      src/afb/transport        Go-Back-N requester and responder
      src/afb/dcqcn            DCQCN RP, NP, admission, profiles
      src/afb/agent            per-GPU process (the only code with sockets)
      src/afb/orchestrate      runs, validity gates
      src/afb/kpi              roofline, metrics, fluid model, stats
      sim/src                  C simulator with PFC
      runs/                    local results, gitignored

      ## Status
      Current phase: 0
      ```
      Run `git check-ignore -v CLAUDE.md`; it must print the `.gitignore` line that matches. Commit only `.gitignore`.
   2. Machine facts. If `~/afb-preflight.txt` exists, parse it. Otherwise run these and keep the output (no sudo needed):
      ```
      nproc
      lscpu | grep -E 'Model name|Thread|Core|Socket'
      grep MemTotal /proc/meminfo
      uname -r
      cat /etc/os-release
      zcat /proc/config.gz | grep -E 'CONFIG_(NET_SCH_(HTB|TBF|RED|NETEM|PRIO)|NET_CLS_U32|IP_ROUTE_MULTIPATH|VETH|INFINIBAND|RDMA_RXE)[= ]'
      for m in sch_htb sch_red sch_tbf sch_netem sch_prio cls_u32; do modinfo -n $m || echo "$m MISSING"; done
      ls /proc/sys/net/ipv4/ | grep multipath
      docker version --format '{{.Server.Version}}'
      docker info --format '{{.OperatingSystem}}'
      containerlab version
      ls -l "$(which containerlab)"
      id -nG
      tshark --version | head -1
      uv --version
      gcc --version | head -1
      ```
      `afb.checks.p0` runs the same list itself, so the check does not depend on the file.
   3. Choose the starting fabric rate from logical CPUs: 8 or more gives 100 Mbit/s, 4 to 7 gives 50 Mbit/s, fewer than 4 gives 25 Mbit/s and an INFO warning. Write it with all machine facts to `runs/machine.json`. Phase 2 confirms or lowers it.
   4. Install missing tools. Each needs sudo, so Claude Code prints the line and waits:
      1. tshark missing: `sudo apt-get install -y tshark` (answer No to the non-root capture question; captures run inside containers).
      2. gcc or make missing: `sudo apt-get install -y build-essential`.
      3. Not in clab_admins: `sudo usermod -aG clab_admins "$USER"`, then Hank runs `wsl --shutdown` from Windows and reopens Ubuntu, because group membership needs a new login.
      4. Containerlab not v0.83.0: `bash -c "$(curl -sL https://get.containerlab.dev)" -- -v 0.83.0` (the documented way to install a specific version).
      5. uv not 0.14.0: `uv self update 0.14.0`.
   5. Python environment: `uv python install 3.14.11`, write `.python-version` as `3.14.11`, write `pyproject.toml` with the values in Section 4.2 item 3, then `uv sync`. Confirm `uv run python -c "import netsniff, yaml"` works.
   6. Copy `verify/report.py` from Routing-Lab-as-Code (commit 5c5ff3c7fd1d42038e2679770b93d73418903764) into `src/afb/checks/report.py` with a header naming the source file and commit, then change it to print the PASS/FAIL/INFO line format above. Add `tests/unit/test_checks_report.py` for that format and the exit codes.
   7. Write the `Makefile` with `CLAB ?= containerlab`, `UV ?= uv`, and targets `help`, `setup` (`uv sync`), `lint` (`uv run ruff check src tests` and `uv run mypy src/afb`), `test` (`uv run pytest -q`), `check-p0`, `check-all`. Later phases add their targets.
   8. Write `.github/workflows/ci.yml` with the header and the `unit` job (Phase 9 adds `sim`, Phase 10 adds `lab`; Section 7.3 shows the finished file):
      ```yaml
      name: ci

      on:
        push:
          branches: ["**"]
        pull_request:
        schedule:
          - cron: "17 6 * * 1"
        workflow_dispatch:

      permissions:
        contents: read

      concurrency:
        group: ${{ github.workflow }}-${{ github.ref }}
        cancel-in-progress: true

      jobs:
        unit:
          runs-on: ubuntu-26.04
          timeout-minutes: 15
          steps:
            - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
            - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
              with:
                version: "0.14.0"
                python-version: "3.14.11"
                enable-cache: true
            - name: Install tshark
              run: sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y tshark
            - run: uv sync --locked
            - run: uv run ruff check src tests
            - run: uv run mypy src/afb
            - run: uv run pytest -q
      ```
      Commit everything.
   9. Push to the existing repo with `git push -u origin main`. If `gh auth status` fails, stop for `gh auth login` and `gh auth setup-git`. Only if `origin` is missing or the remote repo does not exist, use `gh repo create hanksqt/AI-Fabric-Bench --public --source . --remote origin --push` instead. After the push, run `git ls-files | grep -c '^CLAUDE.md$'`; it must print 0.
5. Watch out for:
   1. Docker Desktop. If `docker info` reports `Docker Desktop`, containerlab cannot reach the containers' network namespaces from the Ubuntu distro. FAIL with the message: install Docker Engine inside WSL Ubuntu and turn off WSL integration for this distro in Docker Desktop. Hank's Routing-Lab already deploys, so this is not expected.
   2. `fib_multipath_hash_seed` should be present on 6.18. If WSL ever moves to a kernel without it, nothing breaks: the leaf exec line skips it and the probes still find every path. Record it as INFO.
   3. `CONFIG_INFINIBAND` or `CONFIG_RDMA_RXE` shown as set would make Soft-RoCE possible. It does not change this design (D1), but record it.
6. Check: `make check-p0`
   ```
   PASS machine.cpus: <16> logical CPUs (need >= 4)
   PASS machine.mem: <11.7> GiB (need >= 8)
   PASS kernel.version: <6.18.58.1-1> WSL2
   PASS kernel.qdiscs: sch_htb sch_red sch_tbf sch_netem sch_prio cls_u32 present (built in or module)
   PASS kernel.multipath: CONFIG_IP_ROUTE_MULTIPATH=y
   INFO kernel.hash_seed: fib_multipath_hash_seed present (leaves pin it to 2026 in Phase 1)
   INFO kernel.rdma: CONFIG_INFINIBAND not set, no Soft-RoCE
   PASS docker: <29.10.2> native engine on <Ubuntu 26.04.1 LTS>
   PASS containerlab: 0.83.0, SUID root, user in clab_admins
   PASS tshark: TShark (Wireshark) <4.6.4> (need 4.2.2 or newer)
   PASS gcc: <15.2.0>
   PASS uv: 0.14.0, Python 3.14.11, uv sync clean
   PASS git.claude_md: CLAUDE.md ignored by .gitignore and not tracked
   PASS rate.initial: <100> Mbit/s written to runs/machine.json
   check-p0: PASS (12/12)
   ```

### Phase 1: Fabric bring-up

1. Goal: deploy the 14-node fabric from one data file, with eBGP up, 4-way ECMP installed in both leaf kernels, every GPU reachable, and nothing configured by hand.
2. Depends on: Phase 0.
3. Files: `lab/fabric.yaml`, `src/afb/lab/gen.py`, `lab/afb.clab.yml` (generated), `lab/configs/<node>/*` (generated), `images/switch/Dockerfile`, `images/gpu/Dockerfile`, `images/images.lock`, `src/afb/lab/frrjson.py` (copied), `src/afb/lab/checks_bgp.py`, `src/afb/checks/p1.py`, `tests/unit/test_gen.py`, `tests/unit/test_checks_bgp.py` with fixtures captured from the running lab.
4. Steps:
   1. Write `lab/fabric.yaml` exactly as below. `gen.py` validates it before generating: ranks equal 2 × server + rail, every /31 pair is (even, even plus 1), all IPs unique, every GPU's leaf matches its rail, leaf interface names unique.

      ```yaml
      lab: afb
      rate_bps: 100000000          # default; runs/calibration.json overrides it after Phase 2
      nvlink_factor: 2             # NVLink veth rate = 2 x rate_bps
      mgmt_network: afb-mgmt
      mgmt_subnet: 172.20.31.0/24
      images:
        switch: afb-switch:10.4.4-1
        gpu: afb-gpu:3.14.11-1
      spines:
        spine1: {asn: 65000, loopback: 10.0.1.1}
        spine2: {asn: 65000, loopback: 10.0.1.2}
        spine3: {asn: 65000, loopback: 10.0.1.3}
        spine4: {asn: 65000, loopback: 10.0.1.4}
      leaves:
        leaf0: {asn: 65001, loopback: 10.0.2.1, rail: 0}
        leaf1: {asn: 65002, loopback: 10.0.2.2, rail: 1}
      gpus:
        gpu00: {rank: 0, server: 0, rail: 0, ip: 10.2.0.1, leaf: leaf0, leaf_if: eth5, leaf_ip: 10.2.0.0, nvlink_ip: 10.3.0.0, nvlink_peer: gpu01}
        gpu01: {rank: 1, server: 0, rail: 1, ip: 10.2.1.1, leaf: leaf1, leaf_if: eth5, leaf_ip: 10.2.1.0, nvlink_ip: 10.3.0.1, nvlink_peer: gpu00}
        gpu10: {rank: 2, server: 1, rail: 0, ip: 10.2.0.3, leaf: leaf0, leaf_if: eth6, leaf_ip: 10.2.0.2, nvlink_ip: 10.3.1.0, nvlink_peer: gpu11}
        gpu11: {rank: 3, server: 1, rail: 1, ip: 10.2.1.3, leaf: leaf1, leaf_if: eth6, leaf_ip: 10.2.1.2, nvlink_ip: 10.3.1.1, nvlink_peer: gpu10}
        gpu20: {rank: 4, server: 2, rail: 0, ip: 10.2.0.5, leaf: leaf0, leaf_if: eth7, leaf_ip: 10.2.0.4, nvlink_ip: 10.3.2.0, nvlink_peer: gpu21}
        gpu21: {rank: 5, server: 2, rail: 1, ip: 10.2.1.5, leaf: leaf1, leaf_if: eth7, leaf_ip: 10.2.1.4, nvlink_ip: 10.3.2.1, nvlink_peer: gpu20}
        gpu30: {rank: 6, server: 3, rail: 0, ip: 10.2.0.7, leaf: leaf0, leaf_if: eth8, leaf_ip: 10.2.0.6, nvlink_ip: 10.3.3.0, nvlink_peer: gpu31}
        gpu31: {rank: 7, server: 3, rail: 1, ip: 10.2.1.7, leaf: leaf1, leaf_if: eth8, leaf_ip: 10.2.1.6, nvlink_ip: 10.3.3.1, nvlink_peer: gpu30}
      fabric_links:
        - {leaf: leaf0, leaf_if: eth1, leaf_ip: 10.1.0.1, spine: spine1, spine_if: eth1, spine_ip: 10.1.0.0}
        - {leaf: leaf0, leaf_if: eth2, leaf_ip: 10.1.0.3, spine: spine2, spine_if: eth1, spine_ip: 10.1.0.2}
        - {leaf: leaf0, leaf_if: eth3, leaf_ip: 10.1.0.5, spine: spine3, spine_if: eth1, spine_ip: 10.1.0.4}
        - {leaf: leaf0, leaf_if: eth4, leaf_ip: 10.1.0.7, spine: spine4, spine_if: eth1, spine_ip: 10.1.0.6}
        - {leaf: leaf1, leaf_if: eth1, leaf_ip: 10.1.1.1, spine: spine1, spine_if: eth2, spine_ip: 10.1.1.0}
        - {leaf: leaf1, leaf_if: eth2, leaf_ip: 10.1.1.3, spine: spine2, spine_if: eth2, spine_ip: 10.1.1.2}
        - {leaf: leaf1, leaf_if: eth3, leaf_ip: 10.1.1.5, spine: spine3, spine_if: eth2, spine_ip: 10.1.1.4}
        - {leaf: leaf1, leaf_if: eth4, leaf_ip: 10.1.1.7, spine: spine4, spine_if: eth2, spine_ip: 10.1.1.6}
      nvlinks:
        - {a: gpu00, a_if: eth2, b: gpu01, b_if: eth2}
        - {a: gpu10, a_if: eth2, b: gpu11, b_if: eth2}
        - {a: gpu20, a_if: eth2, b: gpu21, b_if: eth2}
        - {a: gpu30, a_if: eth2, b: gpu31, b_if: eth2}
      ```

   2. `images/switch/Dockerfile`:
      ```
      FROM quay.io/frrouting/frr:10.4.4
      RUN apk add --no-cache iproute2-tc tcpdump ethtool python3
      ```
      `images/gpu/Dockerfile`:
      ```
      FROM python:3.14.11-slim-trixie
      RUN apt-get update \
       && apt-get install -y --no-install-recommends iproute2 tcpdump ethtool procps \
       && rm -rf /var/lib/apt/lists/*
      CMD ["sleep", "infinity"]
      ```
   3. `make images` builds `afb-switch:10.4.4-1` and `afb-gpu:3.14.11-1` from `images/switch` and `images/gpu`, then writes `images/images.lock` with one line per base image from `docker image inspect --format '{{index .RepoDigests 0}}' <image>`, plus `tc -V` and `python3 --version` from inside each built image.
   4. `afb gen` (and `make gen`) writes `lab/afb.clab.yml` and the FRR files. `make check-gen` regenerates into a temporary directory and fails on any difference from the committed files. The topology file has this shape (two nodes shown; the generator writes all 14 nodes and 20 links):
      ```yaml
      name: afb
      mgmt:
        network: afb-mgmt
        ipv4-subnet: 172.20.31.0/24
      topology:
        nodes:
          leaf0:
            kind: linux
            image: afb-switch:10.4.4-1
            binds:
              - ../src:/afb/src:ro
              - ../runs:/afb-run
              - configs/leaf0/frr.conf:/etc/frr/frr.conf
              - configs/leaf0/daemons:/etc/frr/daemons
              - configs/leaf0/vtysh.conf:/etc/frr/vtysh.conf
            sysctls:
              net.ipv4.ip_forward: 1
              net.ipv4.fib_multipath_hash_policy: 1
              net.ipv4.icmp_ratelimit: 0
              net.ipv4.icmp_errors_use_inbound_ifaddr: 1
              net.ipv4.conf.all.rp_filter: 0
              net.ipv4.conf.default.rp_filter: 0
            exec:
              - sh -c 'test -e /proc/sys/net/ipv4/fib_multipath_hash_seed && sysctl -w net.ipv4.fib_multipath_hash_seed=2026 || true'
          gpu00:
            kind: linux
            image: afb-gpu:3.14.11-1
            binds:
              - ../src:/afb/src:ro
              - ../runs:/afb-run
            sysctls:
              net.ipv4.conf.all.rp_filter: 0
              net.ipv4.conf.default.rp_filter: 0
            exec:
              - ip addr add 10.2.0.1/31 dev eth1
              - ip addr add 10.3.0.0/31 dev eth2
              - ip route add 10.2.0.0/16 via 10.2.0.0 dev eth1
              - ethtool -K eth1 gro off
              - ethtool -K eth2 gro off
        links:
          - endpoints: ["leaf0:eth1", "spine1:eth1"]
          - endpoints: ["leaf0:eth5", "gpu00:eth1"]
          - endpoints: ["gpu00:eth2", "gpu01:eth2"]
      ```
   5. FRR files: `frr.conf` per Section 3.4, `daemons` copied from Routing-Lab-as-Code `configs/edge1/daemons` with `ospfd=no`, `vtysh.conf` with `service integrated-vtysh-config`.
   6. Copy `verify/frrjson.py` from Routing-Lab-as-Code (same commit) to `src/afb/lab/frrjson.py`, header naming the source, `DEFAULT_LAB = "afb"`. Write `checks_bgp.py` in the style of Routing-Lab-as-Code `verify/checks.py` (pure functions over parsed JSON, each returning a result object): `bgp_established(summary_json, expected_peers)`, `ecmp_width(route_json, prefix) -> int`, `kernel_multipath_width(ip_route_json, prefix) -> int`.
   7. `make deploy` runs `$(CLAB) deploy -t lab/afb.clab.yml --reconfigure` (no sudo, D25). `make destroy` runs `$(CLAB) destroy -t lab/afb.clab.yml --cleanup`.
   8. `afb.checks.p1` waits up to 90 s for convergence, then checks: all 14 containers running and privileged (`docker inspect -f '{{.HostConfig.Privileged}}'`), `/afb/src/afb/__init__.py` readable and `/afb-run` writable in every container, sysctls as listed (read back with `docker exec ... sysctl -n`), BGP sessions, zebra ECMP width, kernel multipath width (`docker exec clab-afb-leaf0 ip -j route show 10.2.1.0/31`), a ping from every GPU to the other 7 GPUs' fabric IPs (`ping -c 2 -W 1 -I eth1`), a ping over each NVLink pair, GRO off on every GPU interface, and that regenerating from `fabric.yaml` changes no committed file.
   9. Save the JSON that the checks parsed as fixtures and unit-test `checks_bgp.py` against them, as Routing-Lab-as-Code does.
5. Watch out for:
   1. If `apk add iproute2-tc` fails, the FRR image's Alpine release names the package differently; use `apk add iproute2` and confirm `tc -V` inside the image.
   2. The python image's default command is the REPL, which exits without a TTY and takes the node down; the `CMD ["sleep", "infinity"]` line prevents that.
   3. Containerlab sets interface MTU 9500 on veths by default. Every frame here is at most 1098 bytes, so leave it, but never let anything send jumbo frames.
   4. FRR needs a few seconds after deploy; poll, never sleep a fixed time.
   5. If a leaf shows 4 BGP paths but the kernel shows one next hop, check `maximum-paths 4` is inside `address-family ipv4 unicast`.
   6. Every node lists all of its binds itself (no kind-level binds), so there is no question of how containerlab merges bind lists between levels. Relative host paths resolve against the topology file's directory, so `../src` is the repo's `src`.
6. Check: `make check-p1`
   ```
   PASS images: afb-switch:10.4.4-1 and afb-gpu:3.14.11-1 present, digests in images/images.lock
   PASS gen: regenerated lab files match the committed ones
   PASS nodes: 14/14 running, 14/14 privileged
   PASS binds: /afb/src (read-only) and /afb-run mounted in 14/14 containers
   PASS sysctls: hash_policy=1 icmp_ratelimit=0 inbound_ifaddr=1 on 6/6 switches, hash_seed=2026 on 2/2 leaves
   PASS bgp.leaves: leaf0 4/4 and leaf1 4/4 sessions Established
   PASS bgp.spines: 4/4 spines with 2/2 sessions Established
   PASS ecmp.zebra: 8/8 remote GPU prefixes have 4 next hops on their remote leaf
   PASS ecmp.kernel: 8/8 remote GPU prefixes installed with 4 kernel next hops
   PASS reach.fabric: 56/56 GPU pairs answer ping over eth1
   PASS reach.nvlink: 4/4 NVLink pairs answer ping over eth2
   PASS offloads: GRO off on 16/16 GPU interfaces
   check-p1: PASS (12/12)
   ```

### Phase 2: Link shaping and proof that the links are the bottleneck

1. Goal: every port shaped and queued as Section 3.6 says, and measured proof that at the chosen rate the links, not Python or the CPU, set the speed.
2. Depends on: Phase 1.
3. Files: `src/afb/lab/tc.py`, `src/afb/lab/counters.py`, `src/afb/agent/calib.py`, `src/afb/checks/p2.py`, `tests/unit/test_tc.py`, `tests/golden/tc_leaf0_paper_100m.txt`, `runs/calibration.json` (written, gitignored).
4. Steps:
   1. `tc.py`: `render(fabric, profile: str, rate_bps: int, oversub: float = 1.0) -> dict[str, str]` returns one batch text per node. Port classes, rates and leaf qdiscs exactly as Section 3.6. Rates are written in `mbit` or `kbit` with no rounding error (100000000 becomes `100mbit`, 5% control share of 100 Mbit/s becomes `5mbit`). `apply(...)` runs the delete batch with `tc -force -batch -`, then the add batch with `tc -batch -`, one `docker exec -i` each per container.
   2. Golden test: `render(...)["leaf0"]` for profile `paper` at 100 Mbit/s equals `tests/golden/tc_leaf0_paper_100m.txt` byte for byte. Write that file by hand from Section 3.6 (8 ports: eth1 to eth4 uplinks, eth5 to eth8 downlinks), not by running the renderer.
   3. `counters.py`: `qdisc_stats(node) -> list[dict]` from `tc -s -j qdisc show`, `red_options(node, dev) -> dict` from the text of `tc qdisc show dev <dev>` (fields limit, min, max, ecn), `link_stats(node) -> dict[str, dict]` from `ip -s -j link show`, `snmp_udp(node) -> dict` from `/proc/net/snmp`, `host_cpu_idle(seconds) -> float` from the host's `/proc/stat`.
   4. `calib.py` (stdlib only), run in containers with `docker exec`:
      1. `blast --dst IP --rate-bps R --seconds S | --frames N`: sends valid WRITE_MIDDLE frames (Section 3.7, DestQP 0x1FFFFF, increasing PSN) paced at R with the Section 3.9 pacing rule. `--rate-bps 0` means as fast as possible.
      2. `sink --seconds S`: counts frames and bytes on UDP 4791, first and last arrival ns, and its own CPU time.
      3. Both write JSON to `/afb-run/<run_id>/` and chown it to the host uid and gid.
   5. Calibration tests at rate R (start from `runs/machine.json`):
      1. Headroom: remove the qdiscs on gpu00 eth1 and leaf0 eth6, blast gpu00 to gpu10 unshaped for 5 s. Pass if the sink sees at least 4 × R / (1082 × 8) frames per second (46,211 at 100 Mbit/s). The sink is expected to lose packets in its socket buffer here (in the sandbox the receiver handled about 180,000 of 240,000 frames per second), so this one test ignores `UdpRcvbufErrors`.
      2. Accuracy: apply profile `nocc`, blast gpu00 to gpu10 at 1.2 × R for 10 s. Pass if the sink's frame rate × 1082 × 8 is between 98.5% and 100.5% of R.
      3. CPU: in the accuracy run, sender and sink CPU each at most 50% of one core.
      4. Linearity: send exactly 8192 frames at R, R/2 and R/4 (shaping both ports). Pass if T(R/2)/T(R) is within 1.97 to 2.03 and T(R/4)/T(R) within 3.94 to 4.06.
      5. Full load: every GPU blasts to its 6 fabric peers at 1.2 × R / 6 each for 20 s. Pass if every sink receives at least 97% of R, host CPU idle stays at least 20%, `UdpRcvbufErrors` and `UdpSndbufErrors` do not increase in any GPU, and no host NIC qdisc drops.
   6. `make calibrate` runs these five tests. If any test fails at R, it halves R and repeats, down to 25 Mbit/s, then writes the chosen rate and every measurement to `runs/calibration.json`. All later phases read the rate from there, and `make check-p2` reads the same file instead of rerunning the tests when it is newer than the last `make deploy`.
5. Watch out for:
   1. Measured in the spec sandbox (2 cores, Linux 6.18): Python sendto loop 221,733 to 239,741 frames per second unshaped; HTB at 100 Mbit/s delivered 100.01 Mbit/s with the sender at 2% to 9% and the receiver at 6% to 24% of a core. Hank's numbers will differ; the thresholds above are what matter.
   2. `qdisc replace` on an existing pfifo answers "Change operation not supported"; that is why apply deletes first and then adds.
   3. HTB prints "quantum of class is big" when quantum is left to r2q at high rates; the explicit `quantum 1600` avoids it.
   4. A failing full-load test with good single-link numbers means the CPU is the limit. Do not tune code to pass; lower the rate. That is the point of this phase.
6. Check: `make check-p2`
   ```
   PASS tc.render: leaf0 batch matches tests/golden/tc_leaf0_paper_100m.txt
   PASS tc.apply: 40/40 ports have htb root 1:, pfifo 10: and the profile's data qdisc 20:
   PASS tc.red: 24/24 switch data qdiscs show limit 1000000b min 5000b max 200000b ecn
   PASS calib.headroom: <212000> frames/s unshaped, need >= 46211
   PASS calib.accuracy: <99.9>% of 100 Mbit/s delivered (window 98.5 to 100.5)
   PASS calib.cpu: sender <9>% and sink <24>% of one core (limit 50%)
   PASS calib.linearity: T(R/2)/T(R) = <2.00>, T(R/4)/T(R) = <4.00>
   PASS calib.fullload: 8/8 sinks >= 97% of R, host idle <41>%, 0 socket drops, 0 NIC drops
   PASS calib.rate: 100 Mbit/s written to runs/calibration.json
   check-p2: PASS (9/9)
   ```

### Phase 3: RoCEv2 wire format (outside check 1)

1. Goal: byte-exact RoCEv2 headers and ICRC, proved by an independent library (scapy), by Wireshark, and by a capture taken inside the lab.
2. Depends on: Phase 2 (calib emitter and the shaped fabric).
3. Files: `src/afb/wire/bth.py`, `src/afb/wire/icrc.py`, `src/afb/pcap/roce.py`, `src/afb/agent/calib.py` (add `emit`), `tests/unit/test_wire.py`, `tests/unit/test_wire_scapy.py`, `tests/golden/make_roce_frames.py`, `tests/golden/roce_frames.pcap`, `tests/golden/roce_frames.tshark.tsv`, `src/afb/checks/p3.py`.
4. Steps:
   1. `bth.py`: frozen dataclasses `Bth`, `Reth`, `Aeth` with `pack() -> bytes` and `unpack(buf: bytes, offset: int = 0)` classmethods; constants for the opcodes in Section 3.7; `ext_len(opcode) -> int` (RETH 16 on 0x06, 0x0A, 0x0B; ImmDt 4 on 0x09, 0x0B; AETH 4 on 0x11; CNP body 16 on 0x81).
   2. `icrc.py`: `icrc(src_ip: str, dst_ip: str, sport: int, body: bytes) -> bytes` where body is the UDP payload without the ICRC, following the mask rules of Section 3.7 item 6; `seal(src_ip, dst_ip, sport, body) -> bytes` returns body plus ICRC; `verify(src_ip, dst_ip, sport, udp_payload) -> bool`.
   3. Golden values computed while writing this spec with this exact algorithm and confirmed equal to scapy 2.8.0. Frames 4 to 6: source 10.2.1.3, destination 10.2.0.1, source port 49153. All other frames: source 10.2.0.1, destination 10.2.1.3, source port 49152. Every frame: P_Key 0xFFFF, PadCnt 0, payload bytes all zero:

| # | OpCode | Fields | Payload | ICRC (as shown by Wireshark) |
|---|---|---|---|---|
| 1 | 0x06 | DestQP 0x000101, PSN 0, RETH va 0x1000 rkey 0xABCD len 3072 | 1024 | 0xcc4f0d48 |
| 2 | 0x07 | DestQP 0x000101, PSN 1 | 1024 | 0x46c57724 |
| 3 | 0x09 | DestQP 0x000101, PSN 2, AckReq, ImmDt 7 | 1024 | 0x63a9152c |
| 4 | 0x11 | DestQP 0x000201, PSN 2, AETH 0x1F msn 1 | 0 | 0x5c278d76 |
| 5 | 0x11 | DestQP 0x000201, PSN 1, AETH 0x60 msn 1 (NAK) | 0 | 0x46ed7102 |
| 6 | 0x81 | DestQP 0x000201, PSN 0, BECN, 16 zero bytes | 0 | 0x1447de6f |
| 7 | 0x08 | DestQP 0x000101, PSN 5 | 1024 | 0xa44d421e |
| 8 | 0x0A | DestQP 0x000101, PSN 6, AckReq, RETH va 0x2000 rkey 0xABCD len 100 | 100 | 0x48e2af2e |
| 9 | 0x0B | DestQP 0x000101, PSN 7, RETH all zero, ImmDt 64 | 0 | 0xaa7e52d3 |

   4. `test_wire.py`: the 9 golden ICRCs; frame lengths 1098, 1082, 1086, 62, 62, 74, 1082, 174, 78; round trip of 10,000 random headers with a fixed seed; flipping any bit outside the masked fields breaks `verify`, flipping TOS, TTL, IP checksum, UDP checksum, FECN or BECN does not.
   5. `test_wire_scapy.py`: for each golden frame, build Ether/IP/UDP/Raw with scapy, re-dissect as `scapy.contrib.roce.BTH`, set `icrc = None`, rebuild, and compare scapy's ICRC with ours.
   6. `make_roce_frames.py` writes the 9 frames to `tests/golden/roce_frames.pcap` with a small stdlib pcap writer (IP ID 0, DF, TTL 61, UDP checksum 0, TOS 0x6A for data and 0xC0 for control). Generate `roce_frames.tshark.tsv` once with:
      ```
      tshark -r tests/golden/roce_frames.pcap -T fields -E separator=/t -E header=y \
        -e frame.len -e _ws.col.Protocol -e ip.id -e ip.flags.df -e ip.dsfield.dscp -e ip.dsfield.ecn \
        -e udp.srcport -e udp.dstport -e udp.checksum -e infiniband.bth.opcode -e infiniband.bth.destqp \
        -e infiniband.bth.psn -e infiniband.bth.a -e infiniband.reth.va -e infiniband.reth.r_key \
        -e infiniband.reth.dmalen -e infiniband.aeth.syndrome -e infiniband.aeth.msn -e infiniband.immdt \
        -e infiniband.invariant.crc > tests/golden/roce_frames.tshark.tsv
      ```
      Review it by eye against the table above before committing. Generate it with the TShark on Hank's machine (4.6.4); CI runs the same Ubuntu 26.04 package. The test compares fields after normalising them (numbers parsed as integers, booleans as 0 or 1, the first value of a repeated field), so a TShark patch release that only changes formatting does not break it.
   7. `roce.py`: `read_roce(path) -> Iterator[RocePacket]` using `netsniff.capture.pcap.read_pcap` and `netsniff.decode.decode_frame`; keep packets whose `transport` is UDP with destination port 4791; decode BTH and extensions from `DecodedPacket.payload`; carry `network.dscp`, `network.ecn`, timestamps and lengths.
   8. Lab capture: `calib emit --dst 10.2.0.3 --repeat 8` on gpu01 sends the 9 kinds 8 times each (72 frames, through leaf1, a spine and leaf0) and logs every field. Capture on gpu10:
      ```
      docker exec clab-afb-gpu10 timeout 20 tcpdump -i eth1 -s 0 --time-stamp-precision=nano -w /afb-run/p3/gpu10.pcap udp port 4791
      ```
      then chown the file. Decode it with the tshark command above and with `read_roce`, and compare both with the emit log.
5. Watch out for:
   1. Wireshark 4.2.2 showed opcode 0x81 as "Unknown OpCode" and printed no `invariant.crc` for it; Hank's 4.6.4 may name it. Compare CNPs by opcode number and check their ICRC with our own `verify`, whatever TShark prints.
   2. `infiniband.immdt` printed the value twice (`00000040,00000040`) in the sandbox; take the first.
   3. tshark warns "Running as user root" when run as root; run it as Hank on the host.
   4. tcpdump writes classic pcap, which netsniff reads; do not use tshark or dumpcap to capture (they write pcapng).
6. Check: `make check-p3`
   ```
   PASS wire.golden_icrc: 9/9 golden frames give the Phase 3 table ICRC
   PASS wire.scapy: ICRC equals scapy 2.8.0 for 9/9 frame kinds
   PASS wire.roundtrip: 10000/10000 random headers encode and decode unchanged
   PASS tshark.golden: roce_frames.pcap decodes exactly to roce_frames.tshark.tsv
   PASS lab.capture: 72/72 emitted frames captured on gpu10 eth1, TTL 61
   PASS tshark.protocol: 72/72 frames shown as RRoCE by TShark <4.6.4>
   PASS tshark.fields: opcode, destqp, psn, ackreq, reth, aeth and immdt match the emit log for 72/72, ICRC for 64/64 non-CNP
   PASS netsniff.agree: read_roce and tshark agree on every field for 72/72
   PASS wire.ip: IP ID 0, DF 1, UDP checksum 0, data DSCP 26 ECN 2, control DSCP 48 ECN 0
   check-p3: PASS (9/9)
   ```

### Phase 4: Reliable transport and the agent loop

1. Goal: RC queue pairs with Go-Back-N that move messages at line rate when nothing is lost, recover correctly when packets are dropped, and report health numbers that later phases use as validity gates.
2. Depends on: Phase 3.
3. Files: `src/afb/transport/requester.py`, `src/afb/transport/responder.py`, `src/afb/agent/__main__.py`, `src/afb/agent/loop.py`, `src/afb/agent/sockets.py`, `tests/unit/test_transport.py`, `tests/unit/test_stdlib_only.py`, `src/afb/checks/p4.py`.
4. Steps:
   1. `Requester` (pure, no sockets): constructor `(qpn, peer_qpn, line_bps, rate_ctl, rto_ns)` where `rate_ctl` is any object with `rate_bps(now_ns)` and `on_sent(nbytes, now_ns)` (a fixed-rate stub now, DCQCN in Phase 5). Methods: `post(msg_id, nbytes, imm)`, `next_packet(now_ns) -> OutPacket | None`, `on_ack(psn, msn, now_ns)`, `on_nak(psn, now_ns)`, `on_cnp(now_ns)`, `poll_timers(now_ns)`, `next_wakeup_ns() -> int | None`, `counters() -> dict`. Behavior exactly as Section 3.9 item 1.
   2. `Responder` (pure): constructor `(qpn, peer_qpn, notifier)`, `on_data(bth, ext, payload_len, ce, send_ts_ns, now_ns) -> list[OutPacket]` returning ACK, NAK or CNP packets, `completions() -> list[Completion]`, `counters()`. Behavior exactly as Section 3.9 item 2. The first 8 payload bytes of every data packet carry the sender's CLOCK_MONOTONIC ns; the responder keeps a histogram of one-way delay with 10 µs bins up to 2 s.
   3. Unit tests with a fake channel (fixed latency, scripted drops), each asserting exact counters:
      1. 1000 packets, no loss: one completion, 0 NAKs, ACKs = ceil(1000/32) + (1 if 1000 is not a multiple of 32), 0 retransmits.
      2. Packet 100 dropped once: exactly 1 NAK for PSN 100, `retx_packets` equals the packets sent after 100 before the NAK arrived, payload delivered once.
      3. Last packet dropped: no NAK, exactly 1 RTO, delivered.
      4. One duplicate: `dup_drops` 1, no NAK.
      5. Two packets swapped: 1 NAK, Go-Back-N resend, delivered once.
      6. Wrong ImmDt: completion carries an error.
      7. Window: never more than 4096 unacknowledged packets.
   4. `test_stdlib_only.py` parses every module the agent and sampler import and fails on any non-stdlib import.
   5. `loop.py`: one process per GPU; one rx socket bound to 0.0.0.0:4791 with `IP_RECVTOS`; one socket per local QP (Section 3.7 options, `SO_SNDBUFFORCE` 128 KiB), demultiplexed by DestQP; a `selectors` loop whose timeout is the earliest `next_wakeup_ns`; `max_loop_lag_ns` as in Section 3.9 item 5. `__main__.py` takes `--job <path> --rank <r>`, waits until `t_start_ns`, runs the job's transfers for its rank, writes `rank<r>.json`, chowns it, exits 0 only if it saw no errors.
   6. Lab tests (driven by `afb.checks.p4`, profile `nocc` on all ports):
      1. 32 MiB gpu00 to gpu10 (same leaf), then gpu01 to gpu10 (through a spine), then gpu00 to gpu01 (NVLink). The time ratio is elapsed time over expected time, expected = wire bytes × 8 / link rate. For 32 MiB that is (32768 × 1082 + 16 + 4) bytes, 2.8364 s at 100 Mbit/s (the ACKs travel on the receiver's NIC, so they take nothing from this one). Fabric transfers must reach a time ratio of at most 1.02; the NVLink transfer, measured against 2 × R, at most 1.03.
      2. Loss: set leaf0 eth6's data qdisc to `bfifo limit 20000`, send 8 MiB from gpu20 and from gpu30 to gpu10 at the same time, 8 messages each, then restore the profile.
5. Watch out for:
   1. Python 3.13's `socket` module (checked in the spec sandbox) lacks `SO_NO_CHECK`, `SO_SNDBUFFORCE`, `SO_RCVBUFFORCE`, `IP_RECVERR`, `IP_MTU_DISCOVER` and `IP_PMTUDISC_DO`; it has `IP_RECVTOS` (13) and `MSG_ERRQUEUE` (8192). Define the missing ones in `sockets.py` from the Linux headers: SOL_SOCKET options `SO_NO_CHECK` 11, `SO_SNDBUFFORCE` 32, `SO_RCVBUFFORCE` 33; IPPROTO_IP options `IP_MTU_DISCOVER` 10, `IP_RECVERR` 11; value `IP_PMTUDISC_DO` 2. Use `getattr(socket, name, linux_value)` so a future Python that adds them changes nothing.
   2. A NAK can arrive after the requester already rewound for an earlier NAK; ignore NAKs whose PSN is at or above `next_psn`.
   3. Never block on `sendto`. A full send buffer raises `BlockingIOError`; keep the packet and retry when the socket is writable.
6. Check: `make check-p4`
   ```
   PASS unit.transport: <31> transport tests passed
   PASS unit.stdlib_only: agent and sampler import only the standard library
   PASS xfer.same_leaf: 32 MiB gpu00 to gpu10, time ratio <1.006> (limit 1.02), 0 retransmits
   PASS xfer.spine: 32 MiB gpu01 to gpu10 via spine<2>, time ratio <1.007> (limit 1.02), 0 retransmits
   PASS xfer.nvlink: 32 MiB gpu00 to gpu01, time ratio <1.01> against 2 x R (limit 1.03)
   PASS loss.recovery: 2:1 into a 20000 byte buffer: <312> drops, <297> NAKs, 16/16 messages complete and correct
   PASS loss.accounting: retransmitted packets >= drops on every QP, 0 ICRC errors
   PASS health: max loop lag <1.8> ms (limit 5), 0 socket buffer errors, 0 NIC drops
   check-p4: PASS (8/8)
   ```

### Phase 5: ECN marking and DCQCN

1. Goal: DCQCN RP and NP that follow Section 3.10 to the last operation, proved by a hand trace, by an eager reference, and by counters that must agree between the switch and the receivers.
2. Depends on: Phase 4.
3. Files: `src/afb/dcqcn/profiles.py`, `src/afb/dcqcn/rp.py`, `src/afb/dcqcn/np.py`, `tests/unit/test_dcqcn.py`, `tests/golden/dcqcn_trace.json`, `tests/golden/dcqcn_trace.txt`, `scenarios/dcqcn-check-2to1.yaml`, `scenarios/converge-paper.yaml`, `scenarios/converge-tuned.yaml`, `src/afb/checks/p5.py`.
4. Steps:
   1. `profiles.py`: the three reference profiles of Section 3.10 as frozen dataclasses and `scaled(profile, rate_bps) -> ScaledProfile`.
   2. `rp.py`: class `DcqcnRp` with `rate_bps(now_ns)`, `on_sent(nbytes, now_ns)`, `on_cnp(now_ns)`, `state()`. `np.py`: class `DcqcnNp` with `on_ce(now_ns) -> bool` (true means send a CNP). Wire both into `Requester` and `Responder`. The responder logs the CE arrival time that triggered each CNP and the requester logs when that CNP changed its rate; the difference is the CE-to-rate-cut time, whose median is stored in `run.json` for Phase 9.
   3. Hand trace (paper profile at 100 Mbit/s, computed while writing this spec with the Section 3.10 rules; floats are Python `repr` values). Put it in `dcqcn_trace.json` and assert it exactly:

| Event | t (ns) | rc (bit/s) | rt (bit/s) | alpha | t_count |
|---|---|---|---|---|---|
| cnp | 1000000 | 50000000.0 | 100000000.0 | 1.0 | 0 |
| query | 23000001 | 75000000.0 | 100000000.0 | 0.99609375 | 1 |
| query | 45000001 | 87500000.0 | 100000000.0 | 0.9922027587890625 | 2 |
| cnp | 50000000 | 44091129.302978516 | 87500000.0 | 0.9922332167625427 | 0 |
| query | 72000001 | 65795564.65148926 | 87500000.0 | 0.988357305759564 | 1 |
| query | 182000001 | 86946736.39535904 | 87700000.0 | 0.9692036755307565 | 6 |
| query | 204000001 | 87373368.19767952 | 87800000.0 | 0.9654177236732144 | 7 |

   4. Eager reference: a test-only implementation that schedules every K and T expiry as a separate event. On 2,000 seeded random streams of CNPs, sends and queries, the lazy `DcqcnRp` must match it to 1e-12 relative after every event.
   5. Write `dcqcn_trace.txt` from the JSON (one line per row, space separated) for the C simulator's `dcqcn_golden` self test.
   6. Lab tests:
      1. `dcqcn-check-2to1`: gpu10 and gpu11 each send 4 MiB to gpu00, 10 iterations, profile `paper`, seed 1.
      2. `converge-paper` and `converge-tuned`: gpu10 and gpu11 send to gpu00 continuously for 8 s; gpu20 and gpu21 join at 3 s; seeds 1 to 3. Convergence time is the time after 3 s until all 4 flows are within 10% of R/4 for 3 consecutive 100 ms bins (draft Section 7.3), or "not converged".
5. Watch out for:
   1. Marks counted by tc on leaf0 eth5 and CE packets seen by gpu00 must be equal: nothing after the last hop can drop a marked packet except the rx socket, and socket drops make the run invalid anyway.
   2. CNPs travel in the control class; if CNPs sent and received differ, the control class is misclassified (check the u32 filter and DSCP 48).
   3. Alpha starts at 1.0, so the first CNP of every QP halves its rate. That is the paper's behavior, not a bug.
6. Check: `make check-p5`
   ```
   PASS unit.golden: 7/7 rows of the Phase 5 hand trace
   PASS unit.eager: lazy RP equals the eager reference on 2000/2000 seeded streams
   PASS unit.scaling: paper at 100 Mbit/s gives K = T = 22 ms, N = 20 ms, R_AI = 100 kbit/s, R_HAI = 1 Mbit/s
   PASS ecn.accounting: leaf0 eth5 marked <1834> = CE seen by gpu00 <1834>
   PASS cnp.accounting: <96> CNPs sent = <96> received, smallest spacing per QP <20.0> ms >= 20 ms
   PASS rp.reaction: 2/2 senders cut their rate after every CNP; CE-to-rate-cut median <1.2> ms recorded in run.json
   INFO converge.paper: <not converged in 5 s>
   INFO converge.tuned: <0.9> s to within 10% of fair share
   check-p5: PASS (6/6)
   ```

### Phase 6: Collectives, JCT harness and the uncongested baseline (outside check 2)

1. Goal: run any scenario with any seed, reject runs that the CPU or the emulator spoiled, compute every KPI, and show that the rail-aligned ring lands on the theoretical ring time.
2. Depends on: Phase 5.
3. Files: `src/afb/collectives/schedule.py`, `src/afb/orchestrate/run.py`, `src/afb/orchestrate/validate.py`, `src/afb/kpi/roofline.py`, `src/afb/kpi/metrics.py`, `src/afb/kpi/stats.py`, `src/afb/sampler/__main__.py`, `scenarios/ring-rail.yaml`, `tests/unit/test_schedule.py`, `tests/unit/test_kpi.py`, `tests/unit/test_validate.py`, `src/afb/checks/p6.py`.
4. Steps:
   1. `schedule.py`: `schedule(scn, fabric) -> list[Transfer]` (Section 3.8 item 6). A transfer may start on its source rank when every dependency has completed there (received by that rank, or sent and acknowledged by it), plus `compute_ns` if it is the first transfer of an iteration.
      1. Ring AllReduce: 2(n minus 1) steps per iteration; step k on rank r sends S/n bytes (split evenly over Q QPs) to its successor in the scenario's order and depends on rank r's step k minus 1 receive.
      2. AllToAll: every rank sends S/n to each of the other 7 in one step; the next iteration depends on all 7 receives.
      3. Incast: each sender sends M to the target; after the target has all N messages plus compute time, it sends a token (WRITE_ONLY_IMM, DMA length 0, DSCP 48, QP index 255) to every sender, which starts the next iteration.
      4. Converge: duration-based streams instead of iterations.
      Peers in the same server are addressed by NVLink IP, all others by fabric IP.
   2. `test_schedule.py` classifies every transfer's path with the fabric data and asserts the Section 2.2 tables: ring-rail 4 NVLink, 4 same-leaf, 0 spine flows; ring-flat 4 NVLink, 0 same-leaf, 4 spine flows all leaf1 to leaf0; AllToAll 8 NVLink, 24 same-leaf, 24 spine.
   3. `run.py`: `run(scenario, seed) -> Path` does, in order: read `runs/calibration.json`; apply the scenario's tc profile and oversubscription; read counters; choose source ports (only mode `random` in this phase; Phase 7 adds probing and the other modes of Section 3.5); write `job.json` with `t_start_ns` 2 s ahead; start one sampler per switch (`docker exec -d clab-afb-<sw> python3 -m afb.sampler --out /afb-run/<id>/queues-<sw>.csv --period-ms 20`, with `PYTHONPATH=/afb/src`); start the 8 agents with `docker exec -d`; poll for 8 `rank<r>.json` files with a timeout of 3 × the predicted run time plus 30 s; stop samplers; read counters again; run `validate`; compute KPIs; write `run.json`.
   4. `validate.py`: `validate(run_dir) -> Verdict(valid: bool, reasons: list[str])` with these gates: every agent exited cleanly; no host NIC or NVLink qdisc drops; no control class drops on any port; no increase in `UdpRcvbufErrors` or `UdpSndbufErrors`; every agent's `max_loop_lag_ns` at most 5 ms; 0 ICRC errors; host CPU idle at least 15% over the run; leaf ECMP width still 4 after the run (Phase 7 adds one more gate for probed runs). An invalid run is repeated once; if it fails again it is kept, marked invalid, and excluded from KPIs.
   5. `roofline.py`: exact wire bytes per message, `B_eff`, ring, AllToAll and incast roofline times. Unit test: 4 MiB ring AllReduce at 100 Mbit/s is 0.6216 s ± 0.0005.
   6. `metrics.py`: JCT per iteration (iteration end is the latest receive completion of that iteration on any rank), JCT ratio, algbw and busbw (nccl-tests factors), MMR and JFI from uplink byte deltas, one-way delay percentiles, queue percentiles from sampler files. Unit tests: JFI of (1,1,1,1) is 1.0 and of (1,0,0,0) is 0.25; MMR of (2,1,1,0) flows is 2.0.
   7. `stats.py`: per run mean, p50, p95, p99 of the measured iterations; across seeds mean, standard deviation, CV, min, max and a bootstrap 95% confidence interval of the mean (10,000 resamples, fixed seed 0).
   8. Baseline runs: `ring-rail` (S = 4 MiB, order rail, Q = 1, profile `paper`, 5 warm-up plus 100 measured iterations, compute 0, seeds 1 to 5).
5. Watch out for:
   1. If the mean JCT ratio lands between 1.05 and 1.10, per-step latency is the likely cause (14 steps per iteration). Rerun with S = 16 MiB, where the same latency is a quarter of the share; record both in REPORT.md. Do not change the roofline.
   2. The agents and the orchestrator must use CLOCK_MONOTONIC only. Wall-clock time appears only in run ids.
   3. The sampler runs on the Alpine python3 in afb-switch; keep it free of syntax newer than Python 3.10.
6. Check: `make check-p6`
   ```
   PASS unit.schedule: ring-rail 0, ring-flat 4, alltoall 24 spine flows (Section 2.2 tables)
   PASS unit.kpi: 4 MiB ring roofline 0.6216 s at 100 Mbit/s; JFI, MMR, busbw examples
   PASS runs.valid: 5/5 ring-rail runs passed every validity gate
   PASS outside.ring_theory: JCT ratio mean <1.021> over seeds 1 to 5 x 100 iterations (window 1.00 to 1.05)
   PASS outside.ring_tail: largest single iteration ratio <1.043> (limit 1.08)
   PASS rail.no_spine: <0> data bytes crossed any spine during ring-rail
   PASS rail.clean: 0 ECN marks, 0 drops, 0 retransmits in ring-rail
   INFO spread: CV of mean JCT across seeds <0.6>%
   check-p6: PASS (7/7)
   ```

### Phase 7: The ECMP problem and its fixes

1. Goal: reproduce ECMP collisions with the rail-unaware ring, show that the measured slowdown matches the fluid prediction for the actual hash outcome of each run, and measure QP scaling and path-aware entropy.
2. Depends on: Phase 6.
3. Files: `src/afb/lab/probe.py`, `src/afb/kpi/fluid.py`, `scenarios/ecmp-*.yaml`, `scenarios/a2a-*.yaml`, `tests/unit/test_fluid.py`, `tests/unit/test_sport.py`, `src/afb/checks/p7.py`.
4. Steps:
   1. `probe.py`: `probe(node, src_ip, dst_ip, sports) -> dict[int, int]` runs the Section 3.5 probe inside the GPU container (a small stdlib helper module in `afb.agent`), returns sport to spine. `choose_sports(mode, qps, probe_map, seed)` implements `random`, `aware` and `worst`.
   2. `fluid.py`: `predict_ratio(flows, caps) -> float`, max-min progressive filling over links (NIC, uplink, spine downlink, destination NIC, NVLink at 2 × R) until every subflow finishes, normalised to the ideal. Port the prototype used for Section 2.3. Unit tests: 4 flows on 4 distinct spines gives 1.0; 2 on one spine gives 2.0; exhaustive average over all 256 Q = 1 assignments gives 2.125 exactly; seeded Monte Carlo for Q = 4 gives 1.537 ± 0.03.
   3. Scenarios (all S = 4 MiB, order flat unless stated, 5 warm-up plus 25 measured iterations):
      1. `ecmp-random-q1`: Q = 1, sport random, profile `nocc-deep`, seeds 1 to 20.
      2. `ecmp-worst`: Q = 1, sport worst, `nocc-deep`, seeds 1 to 3.
      3. `ecmp-aware`: Q = 1, sport aware, `nocc-deep`, seeds 1 to 5.
      4. `ecmp-random-q{2,4,8,16}`: sport random, `nocc-deep`, seeds 1 to 10 each.
      5. `ecmp-random-q1-paper` and `ecmp-random-q1-tuned`: as item 1 with the CC profiles, same seeds, to show how collisions and congestion control interact.
      6. `a2a-1to1-random`, `a2a-2to1-random`, `a2a-2to1-aware`: AllToAll, S = 4 MiB per rank, `nocc-deep`, oversub 1 or 2, seeds 1 to 5.
   4. Extend `run.py` to probe every source port it uses before writing `job.json` and to store the probe map in `run.json`. Add the validity gate: for every probed run, each uplink's data bytes are within 2% of the share the probe map predicts.
   5. For every run, compute the predicted ratio from that run's actual subflow to spine mapping with `fluid.py`, and store it next to the measured ratio.
   6. `nocc-deep` (6 MB drop-tail, no DCQCN) isolates ECMP: flows sharing a link split it like a FIFO, with no congestion control dynamics on top. At most 4 flows of 512 KiB share an uplink per step, which peaks below 1.6 MB of queue, so no drops are expected.
5. Watch out for:
   1. Source ports must be unique per GPU. `choose_sports` draws without replacement.
   2. The probe map changes after a WSL restart. Never reuse a probe map from an earlier run.
   3. If a run's uplink byte shares disagree with the probe map by more than 2%, the probe and data packets did not hash the same way; the run is invalid (the gate added in step 4) and Appendix A explains what to check.
6. Check: `make check-p7`
   ```
   PASS probe.map: <640> source ports probed, 4/4 spines seen from each leaf, a second probe agrees 100%
   PASS runs.valid: 123/123 ECMP runs valid
   PASS ecmp.fluid_match: <20>/20 ecmp-random-q1 runs within 10% of their own fluid prediction
   PASS ecmp.worst: ratio <3.97> (window 3.6 to 4.4)
   PASS ecmp.aware: ratio <1.02>, within 3% of ring-rail <1.021>
   PASS ecmp.qp_scaling: mean ratio falls with Q, <2.08 1.74 1.55 1.39 1.27> for Q = 1 2 4 8 16 (each at most the previous + 0.05)
   PASS ecmp.counters: uplink MMR and JFI from byte counters within 2% of the probe map prediction in 123/123 runs
   INFO ecmp.random: mean ratio <2.08> over 20 seeds (predicted 2.125), k = 1 in <2>/20 seeds (predicted 9.4%)
   INFO a2a: 1:1 random <1.02>, 2:1 random <1.78>, 2:1 aware <1.35> (predicted 1.023, 1.80, 1.333)
   INFO ecmp.with_cc: ring-flat random mean ratio nocc-deep <2.08>, paper <2.9>, tuned <2.2>
   check-p7: PASS (7/7)
   ```

### Phase 8: Late congestion control and its fixes

1. Goal: show that congestion control which reacts late, or over-reacts, slows incast, and measure how early marking, collective-tuned DCQCN and receiver-driven admission change JCT, drops and queueing delay.
2. Depends on: Phase 7 (all ECMP machinery stays; incast senders use sport `random`).
3. Files: `src/afb/dcqcn/admission.py` (wire it in), `scenarios/incast*.yaml`, `scenarios/sweep-kmin-*.yaml`, `src/afb/checks/p8.py`, `runs/p8-summary.md` (generated).
4. Steps:
   1. Admission per Section 3.10 item 11: RTS from the requester, grants from the target, the requester never sends at or above its PSN limit. Unit tests with the fake channel: 7 senders, W = 64, at no time more than 64 granted but unreceived packets; every message completes; grants rotate round robin.
   2. Scenarios: incast 2:1, 4:1, 7:1 (senders from Section 2.2) times profiles `nocc`, `nocc-deep`, `late`, `paper`, `tuned`, `admission`; M = 2 MiB per sender, 5 warm-up plus 50 measured iterations, compute gap 100 ms, seeds 1 to 3. That is 54 runs.
   3. Kmin sweep: incast 4:1, profiles `sweep-5000`, `sweep-100000`, `sweep-1000000`, `sweep-5000000` (Section 3.6), seeds 1 to 3. These are the draft's ECN test points plus the paper's Kmin.
   4. KPIs per run: JCT ratio, drops at leaf0 eth5, retransmitted packets, NAKs, RTOs, ECN marks, CNPs, peak and p99 queue from the sampler, p50 and p99 one-way delay of data packets.
   5. Write `runs/p8-summary.md`: one table per N with profiles as rows.
5. Watch out for:
   1. Predicted by the Python prototype written for this spec (1 MB buffer, 2 MiB per sender, seeds 1 to 3): paper about 2.9, 3.8 and 2.4 for 2:1, 4:1 and 7:1; tuned about 1.15 with no drops up to 4:1; late drops at every N. These are guides, not targets.
   2. `nocc-deep` will show good JCT with very large queueing delay (up to 6 MB, 480 ms at 100 Mbit/s). That is the buffer-bloat side of "no congestion control"; the one-way delay KPI is what exposes it.
   3. Admission adds one RTT of control traffic before each message; at small messages that overhead shows up in JCT and must not be hidden.
6. Check: `make check-p8`
   ```
   PASS runs.valid: 66/66 incast and sweep runs valid
   PASS acct.marks: tc marks equal CE seen at the target in 66/66 runs
   PASS acct.bytes: every message delivered exactly once in 66/66 runs
   PASS problem.late: late profile dropped <1230> packets at 7:1 (must be > 0)
   PASS problem.paper: paper DCQCN 4:1 mean ratio <3.1> (must be >= 1.5)
   PASS fix.tuned: tuned 4:1 mean ratio <1.15> (must be <= 0.6 x paper), 0 drops at 2:1 and 4:1
   PASS fix.admission: 0 drops at 2:1, 4:1 and 7:1, peak queue <72> KB (must be <= 128 KB)
   INFO table: runs/p8-summary.md written
   INFO sweep: 4:1 mean ratio for Kmin 5 KB, 100 KB, 1 MB, 5 MB: <...>
   check-p8: PASS (7/7)
   ```

### Phase 9: PFC simulator in C (outside check 3)

1. Goal: a discrete-event simulator of the same fabric that matches hand calculations and a published result for PFC, agrees with the emulator where both apply, and then answers what PFC would have done.
2. Depends on: Phase 8 (it imports schedules, probe maps and measured CNP response times from real runs).
3. Files: `sim/src/*.c`, `sim/src/*.h`, `src/afb/sim/export.py`, `src/afb/sim/parse.py`, `scenarios/sim-*.yaml`, `src/afb/checks/p9.py`, Makefile targets `sim` and `sim-test`.
4. Steps:
   1. Build: `make sim` runs `gcc -std=c11 -O2 -Wall -Wextra -Werror -o build/afbsim sim/src/*.c -lm`.
   2. Implement the model of Section 3.11: heap of events in ps, ports with two strict-priority classes, RED marking with the profile values, tail drop, PFC with ingress accounting, refresh and XON, hosts with the Section 3.9 transport and Section 3.10 DCQCN and admission.
   3. Self tests exactly as Section 3.11 item 8, run by `make sim-test` (each prints PASS or FAIL lines in the common format). Neither `make sim` nor `make sim-test` may depend on uv or Python, so the CI `sim` job needs only gcc. Add this job under `jobs:` in `ci.yml`:
      ```yaml
        sim:
          runs-on: ubuntu-26.04
          timeout-minutes: 15
          steps:
            - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
            - run: make sim sim-test
      ```
   4. `export.py`: `export(scenario, seed, probe_map, calib) -> Path` writes the Section 3.11 input format from the same `schedule()` output the emulator ran. `host_ctrl_latency_ps` is the median time between a CE arrival at a responder and the matching rate cut at the requester, measured in the Phase 5 and Phase 8 runs (`run.json`).
   5. Cross-validation, PFC off, against the emulator runs already on disk:
      1. `ecmp-random-q1` seeds 1 to 5 with their probe maps: simulated ratio within 10% of measured.
      2. Incast 4:1 with `nocc`, `paper`, `tuned`: simulated mean ratio within 20% of measured, and the same order of the three profiles.
   6. PFC scenarios (simulator only):
      1. Incast 2:1, 4:1, 7:1 at lab rate with PFC on (Xoff 20,000, Xon 10,000, headroom from Section 2.4 item 4), with no DCQCN, paper and tuned.
      2. Victim flow: incast to gpu00 from gpu10, gpu20, gpu11, gpu21, gpu31, plus a victim gpu01 to gpu30 pinned to the same spine as gpu11's flow. Report victim throughput with PFC on and off.
      3. Wide star at 40 Gbps reference speed: N = 2, 4, 8, 16, 32, 64 senders into one port (draft Section 7.2), PAUSE frames per second per hop (XON excluded), total paused time, drops.
5. Watch out for:
   1. Picosecond arithmetic: compute serialization time as `bytes * 8 * 1000000000000 / rate_bps` in 128-bit or with a check that it divides exactly; all lab and reference rates here divide exactly.
   2. The same random stream must not be shared between RED and source port choice, or changing one setting reshuffles the other. Keep one generator per purpose, each seeded from the run seed.
   3. Predicted (reasoning, not computed): with PFC on, the victim flow drops far below its fair rate because the spine to leaf0 link it shares with gpu11's incast flow is paused for traffic going to a different destination. The check only requires the simulator to report it.
6. Check: `make check-p9`
   ```
   PASS sim.build: build/afbsim compiled with -std=c11 -O2 -Wall -Wextra -Werror
   PASS outside.pfc_single_link: XOFF 962160000 ps, PAUSE at upstream 977280000 ps, 12 frames, peak 12984 B, XON 2605920000 ps, resume 2621040000 ps, 0 drops at 12984 B, 1 drop at 12983 B
   PASS sim.pfc_incast_2to1: senders <50.0>% and <50.0>% of line rate, paused <49.1>% of the time, 0 drops
   PASS outside.parking_lot: H4 <50.2>% of line rate (paper about 50%), H1 to H3 <16.6>% each, 0 drops
   PASS sim.headroom_bound: 1000/1000 runs within 2Cd + 2 MTU + 64 bytes
   PASS sim.dcqcn_golden: 7/7 trace rows match the Python values to 1e-12
   PASS xval.ecmp: <5>/5 ecmp-random-q1 runs within 10% of the emulator
   PASS xval.incast: nocc, paper, tuned 4:1 within 20% of the emulator and in the same order
   PASS pfc.lossless: 7:1 with PFC at lab rate: 0 drops, <410> PAUSE frames
   INFO pfc.victim: victim at <38>% of R with PFC, <97>% without
   INFO pfc.star: PAUSE/s per hop at 40 Gbps for N = 2, 4, 8, 16, 32, 64: <...>
   check-p9: PASS (9/9)
   ```

### Phase 10: Benchmark suite, report, README and full CI

1. Goal: one command reruns everything, one generated report presents it honestly, and CI proves on free runners that the lab still builds and behaves.
2. Depends on: Phase 9.
3. Files: `scenarios/suite.yaml`, `src/afb/report/build.py`, `src/afb/report/plots.py`, `REPORT.md`, `README.md`, `docs/decisions.md`, `docs/img/*.png`, `.github/workflows/ci.yml` (sim and lab jobs), `src/afb/checks/p10.py`.
4. Steps:
   1. `suite.yaml` lists every scenario defined in Phases 6 to 9 (and Phase 11 if built) with the seeds given there. Section 6.1 shows the same list as one table. `make bench` runs it with `--resume` (skip any scenario and seed that already has a valid `run.json` for the current git commit). `make bench-quick` runs every scenario with seeds 1 to 3 and 10 measured iterations.
   2. `make report` writes REPORT.md from `runs/*/run.json` only: machine and versions, calibration, rank and rail table, the Section 2.6 scaling table with the measured rate, one section per group (baseline, ECMP, congestion control, simulator, stretch) with mean, standard deviation, CV, 95% CI, p50, p95 and p99, prediction next to measurement where one exists, the label of every number, and run ids. CV above 5% is flagged.
   3. Plots with matplotlib (PNG into `docs/img/`): ECMP ratio by Q with the predicted curve; per-seed measured versus predicted ratio; incast ratio by profile and N; queue and one-way delay CDFs; simulator PAUSE per second by N.
   4. `make rerun RUN=<id>` reruns one scenario and seed and prints old and new mean JCT ratio.
   5. README.md: what it measures, the topology diagram, the real/emulated/simulated table (Section 2.8), how to run (`make setup images gen deploy calibrate bench report`), the headline results table pulled from REPORT.md, limits (Section 1.6 and the RTT note in Section 2.6), and links to the sources.
   6. Add a `ci-lab` Makefile target. It runs, at `AFB_RATE_BPS` (25 Mbit/s, which overrides `runs/calibration.json` when set) with the calibration thresholds skipped: all of check-p1; the `tc.apply` and `tc.red` items of check-p2; the `lab.capture`, `tshark.protocol`, `tshark.fields` and `netsniff.agree` items of check-p3; and a ring-rail run with S = 1 MiB, 10 iterations, seed 1, that must be valid and complete with 0 drops and JCT ratio at most 1.3 (a loose correctness bound, not a KPI). Then add this job under `jobs:` in `ci.yml`:
      ```yaml
        lab:
          needs: [unit, sim]
          runs-on: ubuntu-26.04
          timeout-minutes: 40
          env:
            CLAB: sudo containerlab
            AFB_RATE_BPS: "25000000"
          steps:
            - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
            - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
              with:
                version: "0.14.0"
                python-version: "3.14.11"
                enable-cache: true
            - name: Install tshark
              run: sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y tshark
            - name: Install containerlab 0.83.0
              run: bash -c "$(curl -sL https://get.containerlab.dev)" -- -v 0.83.0
            - run: uv sync --locked
            - run: make images gen deploy
            - name: Lab smoke checks (correctness only, no KPI thresholds)
              run: make ci-lab
            - name: Collect diagnostics on failure
              if: failure()
              run: |
                sudo containerlab inspect -t lab/afb.clab.yml || true
                for n in leaf0 leaf1 spine1; do
                  docker exec "clab-afb-$n" vtysh -c 'show ip bgp summary' || true
                  docker exec "clab-afb-$n" tc -s qdisc show || true
                done
            - name: Upload run artifacts
              if: always()
              uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
              with:
                name: ci-runs
                path: runs/
                if-no-files-found: ignore
            - name: Destroy lab
              if: always()
              run: sudo containerlab destroy -t lab/afb.clab.yml --cleanup
      ```
      Push, then read the result with `gh run list --workflow ci.yml --branch main --limit 1 --json conclusion,headSha`.
5. Watch out for:
   1. REPORT.md must never contain a number typed by hand. Everything comes from `run.json` files or from a function in `afb.kpi`.
   2. Ask before creating any git tag or GitHub release, even for "v1.0".
6. Check: `make check-p10`
   ```
   PASS suite.complete: <all> scenario and seed pairs in suite.yaml have a valid run
   PASS report.labels: every KPI in REPORT.md carries [REAL], [EMULATED] or [SIMULATED]
   PASS report.runids: <312>/<312> run ids in REPORT.md resolve to runs/<id>/run.json
   PASS report.fresh: regenerating REPORT.md from runs/ changes nothing
   PASS rerun: ring-rail seed 1 rerun mean ratio <1.019> vs <1.021> (within 3%)
   PASS readme: README.md contains the topology, the label table and the limits section
   PASS ci: latest main run <success> at <sha>
   check-p10: PASS (7/7)
   ```

### Phase 11 (stretch): Packet spraying and unordered delivery

1. Goal: show why RoCEv2 RC cannot spray and what an Ultra Ethernet style unordered receiver changes. Clearly labelled as UEC-inspired, not RoCEv2 and not UET.
2. Depends on: Phase 10.
3. Files: `src/afb/transport/rud.py`, sport mode `spray` in `probe.py`, `scenarios/spray-*.yaml`, `src/afb/checks/p11.py`.
4. Steps:
   1. Sport mode `spray`: each QP opens 4 sockets whose source ports reach the 4 spines (from the probe map) and sends packet i on socket i mod 4.
   2. `rud.py`: a responder that accepts any PSN inside a 1024 packet window, tracks a bitmap, sends cumulative ACKs every 32 delivered packets, and after a hole has existed for 5 ms asks for that one PSN with a WRITE_ONLY_IMM control packet to QP index 254 carrying the PSN in ImmDt. The requester resends only that PSN.
   3. Scenarios: ring-flat S = 4 MiB, `nocc-deep`, seeds 1 to 5, with `spray` plus Go-Back-N and `spray` plus RUD; compare with `ecmp-aware`.
5. Watch out for:
   1. On this fabric all paths have equal base delay, so reordering only comes from queueing differences; report the out-of-order rate (draft Section 8.3) next to JCT.
6. Check: `make check-p11`
   ```
   PASS runs.valid: 10/10 spray runs valid
   PASS spray.balance: uplink MMR <1.01> (draft 8.3 expects about 1.0)
   INFO spray.gbn: mean ratio <...>, out-of-order <...> packets per second, NAKs <...>
   PASS spray.rud: mean ratio <1.03> (must be <= 1.10)
   check-p11: PASS (3/3)
   ```

## 6 Benchmark scenarios and KPIs

### 6.1 Scenario catalogue

All at the calibrated rate (100 Mbit/s assumed in the "predicted" column). Iterations are warm-up plus measured. Every scenario has a YAML file in `scenarios/` with the same id.

| Group | Scenario id | Collective and size | Order, Q, sport | CC profile, oversub | Iterations | Seeds | Predicted JCT ratio |
|---|---|---|---|---|---|---|---|
| DCQCN check | dcqcn-check-2to1 | 2:1 incast, 4 MiB per sender | n/a, 1, random | paper, 1 | 0 + 10 | 1 | accounting only |
| Baseline | ring-rail | ring AllReduce 4 MiB | rail, 1, random | paper, 1 | 5 + 100 | 1 to 5 | 1.00 to 1.05 |
| ECMP | ecmp-random-q1 | ring AllReduce 4 MiB | flat, 1, random | nocc-deep, 1 | 5 + 25 | 1 to 20 | 2.125 mean |
| ECMP | ecmp-worst | ring AllReduce 4 MiB | flat, 1, worst | nocc-deep, 1 | 5 + 25 | 1 to 3 | 4.0 |
| ECMP | ecmp-aware | ring AllReduce 4 MiB | flat, 1, aware | nocc-deep, 1 | 5 + 25 | 1 to 5 | 1.0 |
| ECMP | ecmp-random-q2, q4, q8, q16 | ring AllReduce 4 MiB | flat, 2/4/8/16, random | nocc-deep, 1 | 5 + 25 | 1 to 10 | 1.765, 1.537, 1.368, 1.260 |
| ECMP and CC | ecmp-random-q1-paper and ecmp-random-q1-tuned | ring AllReduce 4 MiB | flat, 1, random | paper or tuned, 1 | 5 + 25 | 1 to 20 | not predicted |
| ECMP | a2a-1to1-random | AllToAll 4 MiB per rank | n/a, 1, random | nocc-deep, 1 | 5 + 25 | 1 to 5 | 1.023 mean |
| ECMP | a2a-2to1-random | AllToAll 4 MiB per rank | n/a, 1, random | nocc-deep, 2 | 5 + 25 | 1 to 5 | 1.80 mean (1.333 balanced) |
| ECMP | a2a-2to1-aware | AllToAll 4 MiB per rank | n/a, 1, aware | nocc-deep, 2 | 5 + 25 | 1 to 5 | 1.333 |
| CC | incast{2,4,7}-{nocc,nocc-deep,late,paper,tuned,admission} | N:1 incast, 2 MiB per sender | n/a, 1, random | as named, 1 | 5 + 50, 100 ms compute gap | 1 to 3 | paper 2.9/3.8/2.4; tuned about 1.15 (prototype) |
| CC | sweep-kmin-{5000,100000,1000000,5000000} | 4:1 incast, 2 MiB | n/a, 1, random | sweep-K, 1 | 5 + 50 | 1 to 3 | not predicted |
| CC | converge-paper, converge-tuned | 2 then 4 long flows to gpu00 | n/a | paper or tuned | 8 s | 1 to 3 | convergence time reported |
| Sim | sim-pfc-incast{2,4,7}-{nodcqcn,paper,tuned} | as incast | from probe map | PFC on | as incast | 1 to 3 | 0 drops |
| Sim | sim-victim | 5:1 incast plus victim flow | pinned | PFC on and off | 2 s | 1 | victim far below fair rate with PFC |
| Sim | sim-star-{2,4,8,16,32,64} | N:1 at 40 Gbps | n/a | PFC on, no DCQCN | 20 ms | 1 | PAUSE/s reported |
| Stretch | spray-gbn, spray-rud | ring AllReduce 4 MiB | flat, 1, spray | nocc-deep, 1 | 5 + 25 | 1 to 5 | rud near 1.0 |

1. Runtime estimate for `make bench` at 100 Mbit/s (computed from the predicted ratios plus about 10 s of setup per run): baseline 6 min, ECMP group 75 min, CC group 95 min, simulator 15 min, stretch 10 min, overheads 40 min. About 4 hours in total. `make bench-quick` (seeds 1 to 3, 10 measured iterations) takes about 40 minutes.
2. Only the baseline uses the draft's 100 iterations. ECMP runs measure 25 iterations because a run's paths are fixed, so its JCT barely varies between iterations, while the spread that matters is across hash outcomes, which needs many seeds. Incast runs measure 50 because a 7:1 iteration with paper DCQCN takes about 3 s at lab speed. REPORT.md states both deviations.

### 6.2 KPI definitions

| KPI | Definition | Source | Label |
|---|---|---|---|
| JCT per iteration | end of iteration i minus end of iteration i minus 1, where an iteration ends at the latest receive completion of that iteration on any rank (draft 4.1) | agent CLOCK_MONOTONIC | [REAL] clock, [EMULATED] traffic |
| JCT ratio | mean measured JCT divided by roofline JCT (draft 10.1, roofline per Section 2.1) | `afb.kpi` | [EMULATED] |
| algbw, busbw | S / communication time; busbw = algbw × 2(n minus 1)/n for AllReduce, × (n minus 1)/n for AllToAll | `afb.kpi` | [EMULATED] |
| BusBW efficiency | busbw / R and busbw / B_eff, both reported | `afb.kpi` | [EMULATED] |
| MMR | max over mean of per-uplink load on one leaf, by subflow count (from the probe map) and by bytes (from counters) (draft 8.1) | probe map, `ip -s -j link` | [REAL] |
| JFI | (sum of x)^2 / (N × sum of x^2) over a leaf's 4 uplinks' data bytes, from 1/N to 1.0 (draft 8.4) | interface counters | [REAL] |
| Drops | data class drops on switch ports during the run | `tc -s -j qdisc` | [REAL] |
| ECN marks | RED `marked` on switch ports; must equal CE seen by receivers | tc and agents | [REAL] |
| CNPs, NAKs, RTOs, retransmits | per QP counters | agents | [EMULATED] |
| Queue p99 and peak | from 20 ms samples of data class backlog; the peak is a lower bound between samples | sampler | [REAL] |
| One-way delay p50, p99 | data packet arrival minus the send time carried in its payload | agents, shared clock | [REAL] clock |
| Convergence time | time after T0 until all flows are within 10% of fair share for 3 consecutive 100 ms bins (draft 7.3) | agents | [EMULATED] |
| PAUSE frames per second per hop | PAUSE frames sent per port per second, zero-quanta XON excluded (draft 7.2) | simulator | [SIMULATED] |
| Paused fraction, victim throughput | time a port spends paused; victim flow rate | simulator | [SIMULATED] |
| Out-of-order rate | packets arriving above the expected PSN per second (draft 8.3) | agents | [EMULATED] |

### 6.3 Repetition and spread

1. Each run reports mean, p50, p95 and p99 of its measured iterations.
2. Each scenario reports, across seeds, the mean of run means, standard deviation, CV, min, max and a bootstrap 95% confidence interval (10,000 resamples, seed 0).
3. The draft calls a 5% CV an illustrative reference point. REPORT.md flags any scenario above it and says why where known (for example, ecmp-random-q1 is spread by design because each seed draws a different hash outcome; its per-run comparison is against its own fluid prediction).
4. Repeatability check: `make rerun` of ring-rail seed 1 must land within 3% of the stored mean (Phase 10).
5. Invalid runs (Phase 6 gates) are listed in REPORT.md with their reasons and never enter a KPI.
6. Every table prints the prediction next to the measurement when one exists, with the source of the prediction (exact math, Monte Carlo, prototype, or hand calculation).

## 7 Testing and CI

### 7.1 Test layers

1. Unit tests (`tests/unit`, no Docker, run everywhere and in CI): wire encoding and ICRC goldens, scapy oracle, tshark golden decode, tc rendering golden, generator invariants, BGP check functions on captured fixtures, transport state machines with a fake channel, DCQCN hand trace and eager reference, admission, schedule path classes, roofline and KPI math, fluid model, stats, validity gates on synthetic run directories, the stdlib-only import rule, the check report format.
2. Simulator self tests (`make sim-test`, no Docker, CI): the five Section 3.11 cases.
3. Lab tests (`tests/lab`, marked `lab`, need a deployed fabric): thin pytest wrappers around the phase check functions, so `uv run pytest -m lab` and `make check-all` exercise the same code.
4. Phase checks (`make check-pN`): the acceptance gate for each phase, on Hank's laptop.
5. CI never asserts a KPI value. Shared runners have noisy CPUs; CI proves the lab builds, converges, shapes, decodes and completes a collective correctly. KPI numbers come only from Hank's machine and are labelled with its `runs/machine.json`.

### 7.2 What must be covered

1. Every opcode in Section 3.7 is encoded, decoded, ICRC-checked, and decoded by tshark in a test.
2. Every transport rule in Section 3.9 has a fake-channel test with exact counters.
3. Every DCQCN rule in Section 3.10 is reached by at least one row of the hand trace or by the eager comparison (a unit test asserts that the random streams hit fast recovery, additive increase and hyper increase at least once each).
4. Every validity gate in Phase 6 has one passing and one failing synthetic run directory.
5. The Section 2.2 flow tables are asserted from `schedule()` output.
6. The ECMP predictions in Section 2.3 are asserted from `fluid.py` (exact 2.125 for Q = 1).

### 7.3 CI workflow

`.github/workflows/ci.yml`. Phase 0 adds the `unit` job; Phase 9 adds `sim`; Phase 10 adds `lab`. No secrets, no API keys, free GitHub-hosted runners only. Actions are pinned by commit SHA.

```yaml
name: ci

on:
  push:
    branches: ["**"]
  pull_request:
  schedule:
    - cron: "17 6 * * 1"
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  unit:
    runs-on: ubuntu-26.04
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
        with:
          version: "0.14.0"
          python-version: "3.14.11"
          enable-cache: true
      - name: Install tshark
        run: sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y tshark
      - run: uv sync --locked
      - run: uv run ruff check src tests
      - run: uv run mypy src/afb
      - run: uv run pytest -q

  sim:
    runs-on: ubuntu-26.04
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - run: make sim sim-test

  lab:
    needs: [unit, sim]
    runs-on: ubuntu-26.04
    timeout-minutes: 40
    env:
      CLAB: sudo containerlab
      AFB_RATE_BPS: "25000000"
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
        with:
          version: "0.14.0"
          python-version: "3.14.11"
          enable-cache: true
      - name: Install tshark
        run: sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y tshark
      - name: Install containerlab 0.83.0
        run: bash -c "$(curl -sL https://get.containerlab.dev)" -- -v 0.83.0
      - run: uv sync --locked
      - run: make images gen deploy
      - name: Lab smoke checks (correctness only, no KPI thresholds)
        run: make ci-lab
      - name: Collect diagnostics on failure
        if: failure()
        run: |
          sudo containerlab inspect -t lab/afb.clab.yml || true
          for n in leaf0 leaf1 spine1; do
            docker exec "clab-afb-$n" vtysh -c 'show ip bgp summary' || true
            docker exec "clab-afb-$n" tc -s qdisc show || true
          done
      - name: Upload run artifacts
        if: always()
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        with:
          name: ci-runs
          path: runs/
          if-no-files-found: ignore
      - name: Destroy lab
        if: always()
        run: sudo containerlab destroy -t lab/afb.clab.yml --cleanup
```

1. `make ci-lab` runs, at `AFB_RATE_BPS` (25 Mbit/s) with the calibration thresholds skipped: all of check-p1; the `tc.apply` and `tc.red` items of check-p2; the `lab.capture`, `tshark.protocol`, `tshark.fields` and `netsniff.agree` items of check-p3; a ring-rail run with S = 1 MiB, 10 iterations, seed 1, that must be valid and complete with 0 drops and JCT ratio at most 1.3 (a loose correctness bound, not a KPI).
2. The weekly cron (Monday 06:17 UTC) catches upstream drift in images and apt packages, as Routing-Lab-as-Code does with its weekday schedule.
3. `AFB_RATE_BPS`, when set, overrides `runs/calibration.json` for every command. It exists only for CI.

## 8 CLAUDE.md and .gitignore text

### 8.1 CLAUDE.md (create in Phase 0 step 1; never commit or push it)

```
# AI-Fabric-Bench: notes for Claude Code

This file is local only. It is in .gitignore and must never be committed or pushed.
PROJECT_SPEC.md is the source of truth. Read it before working.

## Skill rule (apply every session)
1. At the start of every phase, check the list of available skills, load every
   skill that fits the work, and follow it.
2. Check again whenever the kind of work changes: planning, writing code,
   testing, debugging, reviewing, checking that it works, writing docs.
3. If two skills overlap, use the more specific one.
4. Never wait for Hank to name a skill, and never ask whether to use one.
5. Skills shape how the work is done. They never override the spec's decisions,
   versions, working rules or check outputs. If they conflict, follow the spec
   and say what was skipped in the commit message.

## Working rules
1. Build phases in order (PROJECT_SPEC.md Section 5). A phase is done only when
   make check-pN prints the expected output. Run make check-all before the next.
2. Stop and wait only for sudo, a password, or gh auth login. Ask before
   creating any git tag or GitHub release. Do everything else without asking.
3. Never commit CLAUDE.md, runs/ contents, build/, .venv/, or captures other
   than tests/golden/*.pcap.
4. CI runs on free GitHub runners with no API key and no secrets.
5. Containerlab runs without sudo here (clab_admins). Use make deploy and
   make destroy. Only CI uses sudo containerlab.
6. Every number in REPORT.md comes from runs/*/run.json and carries [REAL],
   [EMULATED] or [SIMULATED]. Never type a result by hand.
7. afb.agent, afb.sampler and what they import use only the Python standard
   library. The sampler must also run on Python 3.10.
8. Never tune code toward a number the spec marks as predicted. Report the gap.
9. Commit messages: "phaseN: what changed". Small commits.

## Map
lab/fabric.yaml          topology source of truth (make gen)
src/afb/wire             RoCEv2 headers and ICRC
src/afb/transport        Go-Back-N requester and responder
src/afb/dcqcn            DCQCN RP, NP, admission, profiles
src/afb/agent            per-GPU process (the only code with sockets)
src/afb/orchestrate      runs, validity gates
src/afb/kpi              roofline, metrics, fluid model, stats
sim/src                  C simulator with PFC
runs/                    local results, gitignored

## Status
Current phase: 0
```

### 8.2 .gitignore (create in Phase 0 step 1, commit first)

```
# local only, never committed
CLAUDE.md
.claude/

# python
__pycache__/
*.py[cod]
.venv/
.pytest_cache/
.mypy_cache/
.ruff_cache/

# build output and lab runtime
build/
runs/*
!runs/.gitkeep
clab-*/
.clab/
*.log

# captures (golden test captures are tracked)
*.pcap
*.pcapng
!tests/golden/*.pcap

# editors and OS
.vscode/
.idea/
*.swp
.DS_Store
Thumbs.db
```

## Appendix A: Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `containerlab deploy` says permission denied | Not in clab_admins, or the group was added without a new login | `id -nG` must list clab_admins; otherwise Phase 0 step 4.3, then `wsl --shutdown` from Windows |
| Deploy works but no interfaces appear in containers | Docker Desktop instead of a native engine | Phase 0 watch-out 1 |
| GPU nodes exit right after deploy | Image default command ended | afb-gpu must have `CMD ["sleep", "infinity"]` |
| `tc qdisc add ... red` says unknown qdisc kind | sch_red module not available in the running WSL kernel | `modinfo -n sch_red`; run `wsl --update` from Windows, restart WSL |
| `Error: Change operation not supported` from tc | `replace` on an existing qdisc of the same kind | Delete the root first (Section 3.6 item 2) |
| BGP sessions stay in Active | Wrong neighbor address or missing `no bgp ebgp-requires-policy` | Compare with Section 3.4; `docker exec clab-afb-leaf0 vtysh -c 'show bgp summary json'` |
| Sessions up, routes not exchanged | RFC 8212 policy requirement | `no bgp ebgp-requires-policy` under `router bgp` |
| Only 1 next hop in the kernel | `maximum-paths 4` missing from the address family | Section 3.4 item 4 |
| All flows hash to one spine | `fib_multipath_hash_policy` still 0 (L3 only, and every flow between two GPUs has the same IPs) | Check the sysctl inside the leaf; containerlab `sysctls` must list it |
| Probes time out | `icmp_ratelimit` not 0 on spines, or TTL not 2 | Check both; spines answer from the inbound address only with `icmp_errors_use_inbound_ifaddr` 1 |
| Probe spine disagrees with byte counters | Probe and data used different 5-tuples (different bound IP or port) | Probe on the QP's own socket after bind (Section 3.5) |
| ICRC errors at the receiver | IP ID not 0 (socket was connected) or TOS/TTL masks wrong | Use unconnected sockets with IP_PMTUDISC_DO; rerun the Phase 3 goldens |
| tshark shows UDP, not RRoCE | Destination port not 4791 | Check the QP socket's sendto address |
| `UdpRcvbufErrors` rises, run invalid | Agent stalled longer than the receive buffer covers | Check `max_loop_lag_ns`, host CPU idle; lower the rate (Phase 2) |
| Host NIC qdisc drops, run invalid | Too many QPs with full send buffers for the NIC queue | Lower `SO_SNDBUFFORCE` or raise the NIC pfifo limit, keeping their product below the limit |
| tc marks differ from CE seen | Marked packets lost after the last hop, or CE read wrong | Check rx socket errors and `IP_RECVTOS` ancillary parsing (ECN is the low 2 bits) |
| CNPs sent but not received | CNPs in the data class behind the queue | u32 filter on `ip tos 0xc0 0xfc` and DSCP 48 on CNPs |
| Root-owned files in runs/ | Agent or capture skipped the chown | Agents chown to `host_uid` and `host_gid` from job.json; fix with `docker exec clab-afb-gpu00 chown -R <uid>:<gid> /afb-run` (no host sudo needed) |
| Ring-rail ratio above 1.05 | Per-step latency share, or DCQCN cuts from unexpected marks | Check marks are 0; rerun at 16 MiB (Phase 6 watch-out 1) |
| Simulator and emulator disagree | `host_ctrl_latency_ps` not taken from measured runs, or different paths | Export from the same run's probe map and measured CNP response time |
| Lab containers vanish when no Ubuntu window is open | WSL shut the idle distro or VM down, taking Docker and every node with it | In `.wslconfig`, `[general]` `instanceIdleTimeout=-1` (documented to disable distro auto shutdown) and `[wsl2]` `vmIdleTimeout=-1`, then `wsl --shutdown` |
| CI lab job times out | Runner slower than a laptop | `AFB_RATE_BPS` 25 Mbit/s and the 1 MiB smoke run; never add KPI thresholds to CI |

## Appendix B: Sources

All links opened, cloned or downloaded on 2026-12-24 unless noted.

1. IETF draft-calabria-bpm-ai-fabric-training-bench-00, Calabria, Pignataro, Wu, Fioccola, Reddy, 30 October 2026, replaces draft-calabria-bmwg-ai-fabric-training-bench: https://www.ietf.org/ietf-ftp/internet-drafts/draft-calabria-bpm-ai-fabric-training-bench-00.html and https://datatracker.ietf.org/doc/draft-calabria-bpm-ai-fabric-training-bench/
2. Zhu et al., "Congestion Control for Large-Scale RDMA Deployments" (DCQCN), SIGCOMM 2015, DOI 10.1145/2785956.2787484: https://www.microsoft.com/en-us/research/publication/congestion-control-for-large-scale-rdma-deployments/ (PDF read from https://courses.cs.duke.edu/fall19/compsci514/papers/dcqcn.pdf)
3. Gangidi et al., "RDMA over Ethernet for Distributed AI Training at Meta Scale", SIGCOMM 2024, DOI 10.1145/3651890.3672233: https://engineering.fb.com/wp-content/uploads/2024/08/sigcomm24-final246.pdf
4. Qian et al., "Alibaba HPN: A Data Center Network for Large Language Model Training", SIGCOMM 2024: https://ennanzhai.github.io/pub/sigcomm24-hpn.pdf
5. Ultra Ethernet Consortium, UE Specification 1.0 (11 June 2025), 1.0.3 release notes (16 July 2026): https://ultraethernet.org/wp-content/uploads/sites/20/2026/07/UE-Specification-1.0.3-release-notes-.pdf
6. "Ultra Ethernet's Design Principles and Architectural Innovations", arXiv 2508.08906: https://arxiv.org/pdf/2508.08906
7. Linux ip-sysctl.rst, v6.6 and v6.18 (fib_multipath_hash_policy, fib_multipath_hash_fields, fib_multipath_hash_seed), and v6.18 net/ipv4/sysctl_net_ipv4.c (seed in `ipv4_net_table`): https://raw.githubusercontent.com/torvalds/linux/v6.18/Documentation/networking/ip-sysctl.rst and https://github.com/torvalds/linux/blob/v6.18/net/ipv4/sysctl_net_ipv4.c
8. Linux include/net/ip.h (`ip_select_ident_segs`), v6.6 and v6.18, and v6.6 net/ipv4/ip_output.c: https://github.com/torvalds/linux/blob/v6.18/include/net/ip.h
9. tc-red(8) and tc-htb(8) man pages: https://man7.org/linux/man-pages/man8/tc-red.8.html and https://man7.org/linux/man-pages/man8/tc-htb.8.html
10. iproute2 tc/tc_red.c (`tc_red_eval_ewma`): https://github.com/iproute2/iproute2/blob/main/tc/tc_red.c
11. NVIDIA nccl-tests PERFORMANCE.md (algbw, busbw, ring AllReduce time), repo HEAD 2aba2b06a8a90ef2d2c57daf5672c37889182b9c: https://github.com/NVIDIA/nccl-tests/blob/master/doc/PERFORMANCE.md
12. NVIDIA DOCA DCQCN CC parameters (rpg_ai_rate 5, rpg_hai_rate 50, rpg_min_rate 1 Mb/s, alpha update period, CNP spacing): https://networking-docs.nvidia.com/doca/sdk/dcqcn-cc-parameters
13. FRR BGP documentation (maximum-paths, multipath-relax, ebgp-requires-policy): https://docs.frrouting.org/en/latest/bgp.html
14. Containerlab v0.83.0 source and docs (install with a version, sudo-less operation and clab_admins, node options, linux kind, `PrivilegedByDefault`): https://github.com/srl-labs/containerlab/tree/v0.83.0 and https://containerlab.dev/install/ , https://containerlab.dev/manual/nodes/ , https://containerlab.dev/manual/kinds/linux/
15. Microsoft WSL2 kernel config-wsl at tag linux-msft-wsl-6.18.58.1 (file header 6.18.52.3; `CONFIG_NET_SCH_RED=m`, `CONFIG_NET_SCH_HTB=m`, `# CONFIG_INFINIBAND is not set`): https://github.com/microsoft/WSL2-Linux-Kernel/blob/linux-msft-wsl-6.18.58.1/arch/x86/configs/config-wsl ; Hank's `wsl --version` output on 2026-12-24 (WSL 3.0.5.0, kernel `6.18.58.1-1`)
16. scapy 2.8.0 `scapy/contrib/roce.py` (BTH ICRC): https://pypi.org/project/scapy/2.8.0/
17. Wireshark 4.2.2 InfiniBand dissector field names, from `tshark -G fields` on the Ubuntu 24.04 package `4.2.2-1.1build3` in the spec sandbox. Hank's machine and the CI runner have 4.6.4 (Appendix C item 10).
18. Hank's repos: https://github.com/hanksqt/Routing-Lab-as-Code (commit 5c5ff3c7fd1d42038e2679770b93d73418903764, 2026-08-02) and https://github.com/hanksqt/Packet_Analyzer (commit 31338fe12e6c1ae120f999960ee963fcd5cd0b67, 2026-09-10)
19. Version pins: git tags of srl-labs/containerlab, FRRouting/frr, actions/checkout, astral-sh/setup-uv, actions/upload-artifact; PyPI JSON for uv, scapy, pytest, pytest-timeout, ruff, mypy, PyYAML, matplotlib; docker-library python versions.json and official-images library/python.
20. Experiments run in the spec sandbox (Ubuntu 24.04 container, Linux 6.18, 2 vCPU, iproute2 6.1.0, Python 3.13): network namespace mock-up of a 2-leaf, 4-spine fabric with static ECMP (probe versus data path, IP ID, TOS and ECN, SO_NO_CHECK, HTB accuracy, Python send and receive rates); scapy plus tshark decode of every opcode; ECMP fluid model; incast DES prototype for DCQCN profiles; PFC single-link timeline; RED Wlog calculation; DCQCN hand trace.

## Appendix C: Open items

Only questions a running lab can answer. Each has a fallback that keeps the phase moving.

1. RED statistics in tc JSON. Whether the container iproute2 versions print RED's marked, early and pdrop in `tc -s -j qdisc show`. Answered in Phase 2. Fallback: parse the text output, as `counters.py` already does for RED options.
2. Alpine package name. Whether `iproute2-tc` exists in the Alpine release under quay.io/frrouting/frr:10.4.4. Answered in Phase 1 by `make images`. Fallback: `apk add iproute2`.
3. Achievable rate. Whether 100 Mbit/s passes all five Phase 2 calibration tests on Hank's laptop. Fallback: halve to 50, then 25 Mbit/s; everything rescales from one setting.
4. Probe fidelity on Hank's kernel. The probe matched the data path 40 of 40 on Linux 6.18.44 in the sandbox; the WSL build `6.18.58.1-1` is the same series but not verified. Answered in Phase 7 by the `ecmp.counters` item. Fallback: discover each source port's spine by sending 200 data packets on it and reading which uplink counter moved (the method used to verify probes in the sandbox).
5. Ring baseline margin. Whether 4 MiB lands within 1.05 of the roofline. Answered in Phase 6. Fallback: 16 MiB (Phase 6 watch-out 1).
6. Containerlab sysctls. Whether all five switch sysctls apply through the `sysctls` key under v0.83.0. Answered in Phase 1. Fallback: set the missing ones in the node's `exec` list with `sysctl -w`.
7. Problem reproduction. Whether paper DCQCN slows a 4:1 incast to at least 1.5 times roofline on this machine, as the prototype predicts. Answered in Phase 8. Fallback: rerun with 8 MiB per sender; if still below 1.5, turn `problem.paper` into an INFO line carrying the measured value, and state in REPORT.md that the paper profile did not over-react here.
8. Control loop speed. The measured median CNP response time (CE arrival to rate cut) on Hank's machine, which sets `host_ctrl_latency_ps` and the size of the RTT gap in Section 2.6 item 4. Answered in Phase 5. Fallback: if the median is above 2 ms, run the Phase 9 cross-validation and PFC scenarios twice, once with the measured latency and once with the dilated real value (3.2 ms RTT, Section 2.6 item 4), and report both so the size of the effect is visible.
9. Alpine python3 version in afb-switch, which bounds the sampler's syntax. Answered in Phase 1 (`images.lock`). Fallback: if it is below 3.10, keep the sampler to Python 3.8 syntax.
10. TShark 4.6.4 field names. The field names and CNP handling were checked on 4.2.2 only. Answered in Phase 3 when the golden TSV is generated on Hank's machine. Fallback: if a field name was renamed, update the field list from `tshark -G fields | grep '^F.*infiniband\.'` and record both names in `roce.py`'s comparison table.
