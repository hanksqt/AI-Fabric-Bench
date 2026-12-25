# Design decisions

The first part lists what I decided or had to change while building. The second part is the list I started from (Section 2.9 of [PROJECT_SPEC.md](../PROJECT_SPEC.md)), and those decisions still hold.

## Changed or decided while building

### Frames of one flow stay in order on every port

A veth port hands frames to whichever CPU is free, so two frames of one flow could swap places. Go-Back-N reads that as loss, and about 1 transfer in 155 resent packets that were never lost. The 24 switch ports now use GRO, which queues frames per port, and the 16 GPU interfaces steer each flow to one CPU (RPS). GRO on the GPU interfaces would also work, but it merges packets before the agent sees them. The steering costs 14 points of idle CPU.

### Agents sleep 200 us between rounds and run at real-time priority

Waking up for every packet doubled the CPU load on WSL2. The sleep adds 0.1 to 0.3 ms to an ACK or CNP. `SCHED_RR` keeps other processes from delaying an agent, and cut the longest delay of a loop from 4.5 ms to 0.6 ms.

### All queue pairs of a GPU share one pacer

A NIC sends at line rate no matter how many queue pairs it has. My first version paced each queue pair at line rate, so in the all-to-all seven of them filled the send buffer. Now they take turns packet by packet, and ACKs count against the same budget.

### The retransmission timeout covers a full queue

The plan was 100 ms (250 us at 40 Gbit/s). With 6 MB of buffer a packet can wait 480 ms, so senders resent data that was only waiting, and the copies overflowed the queue: the worst-case ring dropped 1.3 million packets and never finished. The timeout is now the longer of 100 ms and the time that profile's queue takes to drain.

### The ring's best time leaves ACKs out

The plan charged every data link for ACKs. In both rings a GPU that sends over the fabric receives over NVLink, so its ACKs leave on the other port. With the original formula the measured ring was faster than the "best possible" time.

### A balanced all-to-all at 2:1 has a ratio of 1.0

The plan predicted 1.333 for path-aware ports. Each leaf has 12 flows for 4 uplinks at half speed, so 3 flows share an uplink, and that takes exactly as long as the 6 flows leaving each GPU. 1.333 needs 4 flows on one uplink.

### Runs are reused by a hash of the code, not by commit

`make bench` skips a run if the lab definition and the agent code are the same as today. With the commit id, a typo fix in the README would cost another 3 hours of measuring. The `make check-pN` commands accept runs by older agent code on the same lab and say how many there were.

### A run is also invalid if data and probes disagree

The gate compares every uplink's bytes with what the probes promised, and allows 2% of what the busiest leaf sends. Measured per uplink, a few hundred bytes of neighbour discovery on an unused link would look like an infinite error.

### Path probes are paced

A Linux node sends at most 1000 ICMP errors per second, 50 at once, even with `icmp_ratelimit` set to 0. The path-aware all-to-all needs 768 probes, and sending them all at once made the spines swallow 218 to 311 answers per run. Each GPU now sends 16 probes every 40 ms.

### Benchmarks need a quiet machine

I had a game open on Windows during one batch. The agents woke up 5 to 670 ms late, and 36 of 123 runs were rejected twice. The gate of 5 ms caught nearly all of it, but one run that passed was still 5% slower than it should have been, so I repeated everything from that hour. `host_cpu_idle` can't see this, because WSL only knows about its own load.

### ECN marks are compared after the queue's own drops

The plan said the marks tc counts must equal the marked packets the target sees. A full RED queue marks a packet and then drops it, so in one 7:1 run tc counted 104,764 marks, 14,624 of those packets never left the switch, and the target saw 90,140. The check subtracts the data packets that queue lost, and one unexplained mark still fails it.

### Loss is what the agents miss

The drop counters of the switches also count ARP. ARP can't carry an ECN mark, so RED drops it wherever it would only mark a data packet. I sent 201 ARP requests during one tuned run: 68 got no answer, tc counted 68 drops, and no data was lost. So the loss numbers are data packets sent minus data packets received, and the switch counters are used to confirm them.

### Incasts without congestion control may not finish

With a 1 MB drop-tail queue and no DCQCN, the 4:1 and 7:1 incasts collapse. The receiver sends one NAK per missing packet, so when the resent packet is dropped too, only the 100 ms timeout helps. At 4:1 the three runs got through 3 to 6 of their 55 iterations in 163 seconds, where one should take 0.8 s, and at 7:1 no run finished even its first in 250 seconds. The plan wanted every run valid. I report these as "did not finish" with a lower bound, and they enter no mean. A run with any other profile that hangs still counts as a fault.

### The tuned profile missed its target of zero drops

The plan wanted the tuned profile to be at least 40% faster than the published one at 4:1, with no drops. The published one turned out not to be slow, so there was nothing to be 40% faster than. The tuned one also lost 5 of 1.35 million packets, in one iteration where the queue reached its 1 MB limit. With 7 senders it is slower than the published one and loses about 60,000 packets per run. I left the profile as the plan has it and report the loss.

### Simulated hosts are a little late

In my first simulator every host sent on a perfect clock. Equal senders then stayed in step for the whole run, a full queue kept dropping the same ones, and the 4:1 incast without congestion control finished in 1.15 times the ideal time. In the lab it never finished. Now each frame of a simulated host is up to 0.68 ms late, which is the gap between the median and the 99th percentile of the delay I measured on an idle lab network. Every value I tried from 0.1 ms up gives the same collapse. The PFC scenarios don't use it, because their headroom formula is about cables and frame sizes.

### Two profiles can tie

The plan wanted the simulator to put no control, the published profile and the tuned profile in the same order as the lab. In the lab the last two tie at 4:1: the tuned seeds (1.088 to 1.093) overlap the published ones (1.091 to 1.150). So the check compares the order of two profiles only when their lab seeds don't overlap, and it prints the ties.

### The simulator reads a few more settings than planned

The input format also has the retransmission timeout, the admission window, headroom per port and `-` for a path without a switch (NVLink). Headroom is counted from the frame that crosses Xoff. Counted from Xoff itself, up to one more frame is needed.

### Spraying hurts Go-Back-N less than I expected

The plan was to show why RoCEv2 can't spray packets over several paths. Here it can, almost. All four paths are equally long, so a packet only overtakes another one when their queues differ, and Go-Back-N loses a few percent of the time. The cost is in the resends: a receiver that wants packets in order threw away tens of thousands of good ones per run, and the unordered receiver none. On a fabric with uneven paths or other traffic it should be worse. I haven't measured that.

### A resend counts when the packet leaves

My first counter added up what a rewind was going to resend. Sometimes an ACK then showed that part of it had arrived after all, so those packets never left, but they stayed in the count. Runs of the published DCQCN profile at 4:1 showed 139 to 301 resends and had really sent 6 to 12. Agents and simulator now count a packet when it is sent for the second time, and I repeated every run after that fix.

### Checks don't write into the report

The check of Phase 5 measures live every time. It used to store its runs under the names the report looks for, so running the checks changed REPORT.md. Its runs now have a prefix of their own, like the ones from `make rerun`. Before the first release I found one more hole: when such a run was rejected, it still showed up under Invalid runs. Now only runs that belong to the benchmark are listed.

## The original decisions

### D1 RoCEv2 transport

- Choice: emulate RoCEv2 RC in a userspace Python agent over UDP sockets, putting real BTH, RETH, AETH and ICRC bytes on the wire.
- Alternative: Soft-RoCE (the rdma_rxe kernel driver) with real verbs.
- Reason: The lab machine's WSL kernel is 6.18.58.1, and Microsoft's config-wsl at tag linux-msft-wsl-6.18.58.1 has `# CONFIG_INFINIBAND is not set`, so there is no RDMA stack at all and Soft-RoCE cannot load. Custom kernels are out of scope. Owning the transport also lets the lab instrument every PSN, NAK and rate change.

### D2 Sender implementation

- Choice: Python 3.14 with non-blocking UDP sockets, C only in the simulator.
- Alternative: a C sender with raw sockets.
- Reason: measured before the build, a Python loop that builds BTH and ICRC and calls sendto reached 239,741 packets per second at 4.2 µs per packet on one core, about 20 times the 11,553 frames per second that 100 Mbit/s needs (100,000,000 / (1082 × 8)). The kernel keeps doing routing, TOS and error queues for us.

### D3 Link rate

- Choice: 100 Mbit/s fabric links by default, stepping down to 50 or 25 Mbit/s if the Phase 2 bottleneck test fails.
- Alternative: 1 Gbit/s links.
- Reason: measured at 100 Mbit/s, the HTB-shaped link delivered 100.01 Mbit/s of frames with the sender at 9% and the receiver at 24% of a core. Eight agents at full duplex plus kernel forwarding fit this PC only at this rate. Time dilation (D4) keeps the dynamics.

### D4 Time scaling

- Choice: dilate time by 1/s and keep bytes fixed (Section 2.6).
- Alternative: keep the paper's µs timers.
- Reason: userspace cannot hold 55 µs timers, and the dilation keeps every queue trajectory identical up to the RTT term.

### D5 RoCE MTU

- Choice: 1024 byte payload, 1082 byte frames.
- Alternative: 4096 byte payload with jumbo frames, common in production.
- Reason: Kmin = 5 KB is 4.6 frames at 1082 bytes but only 1.2 frames at 4096, so marking at small thresholds would be one-packet coarse.

### D6 Port queueing

- Choice: HTB root at the link rate with two classes (control, data), RED with ecn on the data class of switch ports.
- Alternative: tbf or netem rate on each port.
- Reason: tbf has no classes, so CNPs would wait behind the queue they report on. RED gives DCQCN's linear marking curve and a byte limit for tail drop.

### D7 RED averaging

- Choice: `burst` = ceil(min / avpkt), which makes tc pick Wlog 1 (computed with iproute2's tc_red_eval_ewma).
- Alternative: the man page's (min+min+max)/(3 × avpkt).
- Reason: switches mark on the instantaneous queue. Wlog 1 means the average moves halfway to the real queue on every enqueue, the closest Linux RED gets.

### D8 Control traffic

- Choice: ACK, NAK, CNP and credit packets use DSCP 48 into a strict-priority HTB class on every port; data uses DSCP 26 with ECT(0).
- Alternative: one FIFO for everything.
- Reason: production RoCE puts CNPs in a high-priority queue. In one FIFO a CNP would wait behind up to 1 MB (80 ms at 100 Mbit/s) of the congestion it reports.

### D9 Routing

- Choice: eBGP in RFC 7938 style, all spines in AS 65000, leaf0 in AS 65001, leaf1 in AS 65002, `maximum-paths 4`.
- Alternative: OSPF, or iBGP with route reflectors as in Routing-Lab-as-Code.
- Reason: it is the standard AI and DC fabric design. Because the spines share one ASN, all four paths have the identical AS path 65000 65002, so multipath works without `bgp bestpath as-path multipath-relax`.

### D10 Hash fields

- Choice: `fib_multipath_hash_policy` 1 (5-tuple).
- Alternative: policy 3 with a custom field set.
- Reason: policy 1 matches switch defaults. No policy can add the BTH destination QP, so E-ECMP is impossible on Linux and is discussed, not built.

### D11 Path discovery

- Choice: TTL 2 probes on the QP's own socket, reading the spine's ICMP time exceeded with IP_RECVERR (MSG_ERRQUEUE).
- Alternative: compute the kernel hash offline.
- Reason: the hash algorithm is not a stable interface (the kernel docs say a seed's mapping may change between kernel versions), WSL updates its kernel on its own, and CI runs another kernel. In a namespace mock-up of this fabric built before the lab, the probe's spine matched the data path for 40 of 40 source ports.

### D12 ECMP fixes

- Choice: QP scaling and path-aware entropy, plus packet spraying as a stretch.
- Alternative: E-ECMP or flowlet DLB.
- Reason: both alternatives need switch ASIC features Linux does not have. QP scaling is Meta's deployed fix; path-aware entropy is the host-side form of their centralized TE.

### D13 NVLink

- Choice: a direct veth between the two GPUs of a server, shaped to 2 × R.
- Alternative: unshaped veth, or no NVLink at all.
- Reason: unshaped, one Python sender spins a core at about 1.8 Gbit/s and steals CPU from the measurement. Without NVLink the rail-aligned ring would have to cross the spines. At 2 × R an NVLink hop is never the slowest edge of a ring step.

### D14 Baseline collective

- Choice: NCCL-style rail-aligned ring as the uncongested baseline and outside check 2.
- Alternative: hierarchical 2D AllReduce.
- Reason: the rail-aligned ring has the same 2(n minus 1)/n roofline as the rail-unaware ring, so the only difference between them is ECMP. That isolates the effect.

### D15 Reliability

- Choice: Go-Back-N with cumulative ACKs every 32 packets, one NAK per gap, RTO as a backstop.
- Alternative: selective repeat.
- Reason: RoCEv2 RC is in-order and NICs use Go-Back-N. Selective repeat appears only in the spraying stretch, as the Ultra Ethernet RUD comparison.

### D16 DCQCN timers

- Choice: lazy timers. On every send opportunity and every CNP, the RP first applies all K and T expiries that fell before that moment, in time order.
- Alternative: real timers in the event loop.
- Reason: the loop wakes 0.1 to 1 ms late, which would distort a 0.4 ms K. The rate only matters when a packet is sent, so catching up at that moment gives exact hardware semantics.

### D17 Orchestration

- Choice: the host CLI starts agents with `docker exec` and exchanges job and result files through a bind-mounted run directory.
- Alternative: a control protocol over the management network.
- Reason: no listening control port to build, secure or debug; `docker exec` behaves the same on the PC and on CI runners; and the files form a complete audit trail of every run.

### D18 Clock

- Choice: CLOCK_MONOTONIC in every container.
- Alternative: PTP or NTP between hosts.
- Reason: all containers share one kernel, so the monotonic clock is the same clock everywhere and one-way latency is exact.

### D19 Socket buffers

- Choice: agents run as root inside their privileged containers and use SO_RCVBUFFORCE and SO_SNDBUFFORCE, then chown every output file to the user's uid and gid.
- Alternative: raise `net.core.rmem_max` on the host.
- Reason: the host sysctl needs sudo after every WSL restart; root-owned output would need sudo to delete.

### D20 Queue sampling

- Choice: a sampler process inside each switch container reads `tc -s -j qdisc show` every 20 ms.
- Alternative: poll from the host with `docker exec`.
- Reason: one `docker exec` costs tens of milliseconds, too slow and too noisy for a 20 ms sample.

### D21 Simulator language

- Choice: C11, one binary, no dependencies.
- Alternative: extend the Python prototype.
- Reason: collectives at 40 Gbps reference speed need on the order of 10^8 events, and the Python prototype already took a second for a 2 MiB incast at lab speed.

### D22 Simulator time

- Choice: integer picoseconds.
- Alternative: floating seconds.
- Reason: frame times are exact integers in ps at 100 Mbit/s (1082 bytes is 86,560,000 ps) and at 40 Gbps (216,400 ps), so hand-calculated timelines can be checked for equality.

### D23 One schedule

- Choice: one Python schedule generator turns a scenario into transfers with dependencies; the emulator runs it and the simulator imports it.
- Alternative: separate traffic models.
- Reason: cross-validation is meaningless unless both run the same flows.

### D24 FRR version

- Choice: quay.io/frrouting/frr:10.4.4.
- Alternative: 10.7.1, the newest release tag on 2026-12-24.
- Reason: 10.4.4 already runs in the CI of my Routing-Lab-as-Code, and the copied JSON helpers were written against its output.

### D25 Containerlab privileges

- Choice: sudo-less containerlab through the clab_admins group (SUID binary since 0.63.0).
- Alternative: `sudo containerlab` as in Routing-Lab-as-Code.
- Reason: one sudo during setup replaces one per deploy. CI keeps `sudo` because runners have passwordless sudo.

### D26 Agent dependencies

- Choice: the agent and sampler use only the Python standard library and run from a read-only bind mount.
- Alternative: install packages into the GPU image.
- Reason: no pip install inside containers, no image rebuild when code changes, identical code on host and container.

### D27 Seeds

- Choice: a seed fixes source ports, start jitter and every random choice in our code. Kernel RED randomness and scheduling are not seedable, so runs repeat per seed and the spread is reported.
- Alternative: fully deterministic runs.
- Reason: impossible on a live kernel; honest spread is better than false precision.

### D28 Port buffer

- Choice: 1 MB per switch egress port by default, 6 MB for the deep-buffer variant, 12 MB for the threshold sweep.
- Alternative: model the DCQCN paper switch's 12 MB shared buffer with dynamic thresholds.
- Reason: tc gives per-port static limits. 1 MB separates the CC profiles clearly in the prototype.

### D29 Congestion fixes

- Choice: collective-tuned DCQCN and receiver-driven admission (credits from the receiver).
- Alternative: DCQCN tuning only.
- Reason: Meta replaced DCQCN with receiver-driven admission for collectives, and Ultra Ethernet's RCCC is the same idea, so both deserve a measurement.

### D30 Reuse

- Choice: copy `verify/frrjson.py`, `verify/report.py` and the BGP check style from Routing-Lab-as-Code (commit 5c5ff3c), and depend on Packet_Analyzer's `netsniff` package pinned to commit 31338fe.
- Alternative: rewrite both.
- Reason: Routing-Lab-as-Code is not an installable package, so its helpers are copied with a header naming the source commit. netsniff is an installable, MIT-licensed, stdlib-only package with the pcap reader and IPv4/UDP decoders this project needs.
