# AI-Fabric-Bench

[![ci](https://github.com/hanksqt/AI-Fabric-Bench/actions/workflows/ci.yml/badge.svg)](https://github.com/hanksqt/AI-Fabric-Bench/actions/workflows/ci.yml)

When GPUs train a model together, every iteration ends with all of them waiting for the slowest flow. I built a small AI network on my PC to measure what that costs in two cases: ECMP puts two big flows on the same link, or several GPUs all send to one.

The 6 switches are FRR routers in containerlab, so the BGP, the ECMP hashing and the queues are the Linux kernel's own. The 8 GPUs are Python agents that speak RoCEv2, and Wireshark decodes their packets as RoCEv2. PFC (the pause frames that keep a RoCE network from dropping packets) doesn't exist on Linux virtual links. I wrote a packet simulator in C for that part.

## Topology

![4 spines, 2 leaves and 4 servers with 2 GPUs each. GPU 0 of every server is on leaf0, GPU 1 on leaf1](docs/img/topology.png)

`gpu00`, `gpu10`, `gpu20` and `gpu30` are on `leaf0` (rail 0). `gpu01` to `gpu31` are on `leaf1` (rail 1). Each leaf has one link to each of `spine1` to `spine4`, so a flow from one rail to the other has 4 equal paths.

The links run at 100 Mbit/s, because my CPU has to forward every packet. I stretched all DCQCN timers by the same factor (400, compared with 40 Gbit/s) and left the byte thresholds alone. The arithmetic is under Scaling in [REPORT.md](REPORT.md).

## Results

JCT is job completion time, the time one iteration of a collective takes. A JCT ratio of 1.00 is the best the links allow, and 2.00 means twice as long. `make report` fills in this table and draws the pictures from the runs.

<!-- headline:start -->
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
<!-- headline:end -->

[REPORT.md](REPORT.md) has the rest: the spread over seeds, queue depths, delays, predictions and the id of every run.

### ECMP collisions

![Two stored runs. On the left two spines carry two flows each and two carry none. On the right every spine carries one flow](docs/img/collision.png)

A ring in plain rank order sends four flows out of `leaf1` at the same moment. The kernel picks a spine for each one by hashing its addresses and ports, and in the run on the left it filled two spines twice and left the other two empty. The whole ring then waits for those two links.

![JCT ratio by number of queue pairs per flow, measured and predicted](docs/img/ecmp_by_q.png)

Splitting every flow over more queue pairs helps, but 16 of them still don't get rid of the problem. Picking the source ports does: I probe which port ends up on which spine and give each flow a spine of its own.

### Incast

![JCT ratio of each congestion control profile with 2, 4 and 7 senders](docs/img/incast_ratio.png)

With a 1 MB buffer and no congestion control (`nocc`), I had to cut off every run with 4 or 7 senders, because most of what they resend gets dropped again and they hardly move forward. Credits from the receiver (`admission`) didn't lose a single packet at any size.

Two results went against my plan. I expected the published DCQCN settings (`paper`) to be slow, and only the first iteration is. My own faster settings (`tuned`) were supposed to lose nothing with 4 senders, but one of the three runs lost a few packets, and with 7 senders they're slower than the published ones.

### Packet spraying

Sending every packet over the next spine fills all four links evenly, whatever the hash does. A RoCEv2 receiver wants its packets in order though, so it threw away good ones and the senders had to send them again. I also wrote a receiver that accepts any order (the idea is from Ultra Ethernet, but it isn't a UET implementation), and with that one nothing had to be resent.

### PFC

PFC stops the drops, but it also pauses traffic that has nothing to do with the incast. The last row of the table is a flow between two GPUs that only shares a spine with a 5:1 incast.

## What is real

Every result in the report has one of these labels.

| Label | What it covers |
| --- | --- |
| [REAL] | Packet forwarding, BGP, ECMP hashing, queues, ECN marks, drops, clocks. All of it is the Linux kernel and FRR. |
| [EMULATED] | RoCEv2 (headers, ICRC, Go-Back-N), DCQCN, NVLink and GPU compute time. Python agents play the NIC, and compute is a sleep. |
| [SIMULATED] | PFC, PAUSE frames, victim flows, anything at 40 Gbit/s, and the predictions. |

## Run it

You need Linux or WSL2 with at least 4 CPUs and 8 GiB of memory, Docker Engine (not Docker Desktop), containerlab 0.83.0, uv 0.14.0, gcc and tshark. Your user has to be in the `clab_admins` group. `make check-p0` tells you what is missing.

```
make setup images gen deploy calibrate
make bench report
```

`make bench` takes about 3 hours here. If you stop it, the next `make bench` continues where it was. `make bench-quick` runs 3 seeds and 10 iterations of each lab scenario and prints the mean ratios.

| Command | What it does |
| --- | --- |
| `make check-p1` to `make check-p11` | Acceptance check of one part, for example BGP and ECMP in `p1`, packets against tshark in `p3` |
| `make check-all` | All of them |
| `make rerun RUN=<id>` | Repeats one run from the report |
| `make sim-test` | The simulator against hand calculations, needs only gcc |
| `make destroy` | Stops the lab |

## Checks

- I capture test traffic in the lab, and TShark has to decode it with the same opcodes, queue pairs and sequence numbers that the agents logged.
- Before each ECMP run I probe the path of every source port. A model turns those paths into a predicted slowdown for that run, and the byte counters of the uplinks have to match.
- The simulator has to reproduce a PFC pause timeline I calculated by hand, the parking lot result from the DCQCN paper, and the lab's own runs with PFC turned off.
- If the CPU, a socket or an emulated NIC got in the way, the run is thrown away. The report lists those runs with the reason.

## Limits

- This isn't RDMA hardware, so compare the ratios and ignore the seconds. PFC numbers come only from the simulator.
- Round trip time doesn't scale with the links, which makes the DCQCN loop in the lab a bit faster than a real one. The report says by how much.
- One job at a time, IPv4 only, 8 GPUs and 2 rails.
- CI builds the lab on a GitHub runner and checks that a collective finishes correctly. It never checks a performance number, because shared runners are too noisy for that.

## Sources

- [IETF draft on benchmarking AI training fabrics](https://datatracker.ietf.org/doc/draft-calabria-bpm-ai-fabric-training-bench/), for the KPI definitions
- [Congestion Control for Large-Scale RDMA Deployments](https://www.microsoft.com/en-us/research/publication/congestion-control-for-large-scale-rdma-deployments/) (DCQCN, SIGCOMM 2015)
- [RDMA over Ethernet for Distributed AI Training at Meta Scale](https://engineering.fb.com/wp-content/uploads/2024/08/sigcomm24-final246.pdf) (SIGCOMM 2024)
- [nccl-tests PERFORMANCE.md](https://github.com/NVIDIA/nccl-tests/blob/master/doc/PERFORMANCE.md), for bus bandwidth
- [Routing-Lab-as-Code](https://github.com/hanksqt/Routing-Lab-as-Code) and [Packet_Analyzer](https://github.com/hanksqt/Packet_Analyzer), two of my earlier projects that this one reuses

[docs/decisions.md](docs/decisions.md) says why it is built this way. [PROJECT_SPEC.md](PROJECT_SPEC.md) is the plan I started from.
