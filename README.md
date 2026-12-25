# AI-Fabric-Bench

[![ci](https://github.com/hanksqt/AI-Fabric-Bench/actions/workflows/ci.yml/badge.svg)](https://github.com/hanksqt/AI-Fabric-Bench/actions/workflows/ci.yml)

GPU training stops at the end of every iteration until the slowest flow of a collective is done, so one bad path or one overloaded port holds up all the GPUs. I built a small AI fabric on my laptop to measure two ways that happens: ECMP hashing several big flows onto the same uplink, and congestion control that reacts too late, or not at all, when many GPUs send to one.

The switches are 6 FRR routers in containerlab with real BGP, real kernel ECMP and real queues. The 8 GPUs are Python agents that speak RoCEv2, and Wireshark decodes their packets as RoCEv2. PFC does not exist on Linux virtual links, so I wrote a packet simulator in C for that part and checked it against hand calculations, a published result and the lab itself.

## Results

A JCT ratio of 1.00 is the best the links allow, and 2.00 means the collective takes twice as long. `make report` fills in this table from the runs. [REPORT.md](REPORT.md) has everything else: spread over seeds, queue depths, delays, predictions and the id of every run.

<!-- headline:start -->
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
<!-- headline:end -->

![JCT ratio by queue pairs per flow](docs/img/ecmp_by_q.png)

## Topology

Four servers with two GPUs each. GPU 0 of every server is on `leaf0` (rail 0), GPU 1 on `leaf1` (rail 1). Every leaf has one link to every spine, so a flow between the rails has 4 equal paths and the kernel picks one by hashing addresses and ports.

```mermaid
graph TB
    subgraph spines["spines, AS 65000"]
        spine1
        spine2
        spine3
        spine4
    end
    leaf0["leaf0, rail 0<br/>AS 65001"]
    leaf1["leaf1, rail 1<br/>AS 65002"]
    leaf0 --- spine1 & spine2 & spine3 & spine4
    leaf1 --- spine1 & spine2 & spine3 & spine4
    subgraph server0["server 0"]
        gpu00 ---|NVLink| gpu01
    end
    subgraph server1["server 1"]
        gpu10 ---|NVLink| gpu11
    end
    subgraph server2["server 2"]
        gpu20 ---|NVLink| gpu21
    end
    subgraph server3["server 3"]
        gpu30 ---|NVLink| gpu31
    end
    leaf0 --- gpu00 & gpu10 & gpu20 & gpu30
    leaf1 --- gpu01 & gpu11 & gpu21 & gpu31
```

The links run at 100 Mbit/s. All DCQCN timers are stretched by the same factor (400 against 40 Gbit/s), and byte thresholds stay as they are. The arithmetic behind that is in the Scaling section of [REPORT.md](REPORT.md).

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

`make bench` takes about 5 hours. If you stop it, the next `make bench` continues where it was. `make bench-quick` runs 3 seeds and 10 iterations of each lab scenario and prints the mean ratios.

| Command | What it does |
| --- | --- |
| `make check-p1` to `make check-p10` | Acceptance check of one part, for example BGP and ECMP in `p1`, packets against tshark in `p3` |
| `make check-all` | All of them |
| `make rerun RUN=<id>` | Repeats one run from the report |
| `make sim-test` | The simulator against hand calculations, needs only gcc |
| `make destroy` | Stops the lab |

## Checks

- TShark decodes the packets the agents send, and every opcode, queue pair and PSN matches what the agents logged.
- Without congestion, the ring takes as long as the theory says it should.
- Before each ECMP run, probes find the spine of every source port. A fluid model turns those paths into a predicted slowdown for that run, and the byte counters of the uplinks have to match the paths.
- The simulator reproduces a PFC pause timeline I calculated by hand, to the picosecond, and the parking lot result from the DCQCN paper.
- A run is thrown away if the CPU, a socket or an emulated NIC got in the way. The report lists those too. An incast that never finishes because its senders keep resending is a result, and the tables show how slow it was at least.

## Limits

- This is not RDMA hardware, and nothing here says how fast a real NIC or switch is. Compare the ratios, not the seconds.
- PFC numbers come only from the simulator.
- Round trip time does not scale with the links. The DCQCN loop in the lab is somewhat faster than a real one slowed down by the same factor, and the report says by how much.
- One job runs at a time, IPv4 only, with 8 GPUs and 2 rails.
- CI proves that the lab builds, converges and finishes a collective correctly. It never checks a performance number, because shared runners are too noisy for that.

## Sources

- [IETF draft on benchmarking AI training fabrics](https://datatracker.ietf.org/doc/draft-calabria-bpm-ai-fabric-training-bench/), for the KPI definitions
- [Congestion Control for Large-Scale RDMA Deployments](https://www.microsoft.com/en-us/research/publication/congestion-control-for-large-scale-rdma-deployments/) (DCQCN, SIGCOMM 2015)
- [RDMA over Ethernet for Distributed AI Training at Meta Scale](https://engineering.fb.com/wp-content/uploads/2024/08/sigcomm24-final246.pdf) (SIGCOMM 2024)
- [nccl-tests PERFORMANCE.md](https://github.com/NVIDIA/nccl-tests/blob/master/doc/PERFORMANCE.md), for bus bandwidth
- [Routing-Lab-as-Code](https://github.com/hanksqt/Routing-Lab-as-Code) and [Packet_Analyzer](https://github.com/hanksqt/Packet_Analyzer), two of my earlier projects that this one reuses

[docs/decisions.md](docs/decisions.md) says why it is built this way. [PROJECT_SPEC.md](PROJECT_SPEC.md) is the plan I started from.
