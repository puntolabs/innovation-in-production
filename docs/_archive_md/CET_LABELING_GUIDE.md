# CET labeling guide (prompt for the AI labeler and for hand checks)

Task: given a US patent's **title, abstract and CPC codes**, return every CET tag that applies (zero or more).
Tag a patent only if the technology is **central to the claimed invention**, not just mentioned as a possible use
("the device may be used in a vehicle" ≠ autonomous_uxs). When in doubt, leave it out.

Output JSON only: `{"tags": ["ai", "cybersecurity"], "rationale": "<= 25 words"}`

| tag | include | exclude |
|---|---|---|
| `ai` | machine learning, neural networks, deep/reinforcement learning, trained models for perception, prediction, recognition, NLP, decision-making | rule-based logic, generic "intelligent" control, statistics without learned models |
| `generative_ai` | (also tag `ai`) generative models: LLMs, foundation/transformer language models, diffusion/GAN content generation, prompt-based systems | discriminative ML only |
| `quantum` | quantum computing, qubits, quantum error correction, quantum sensing/metrology, QKD/quantum networking, enabling hardware (cryogenics, superconducting circuits *for* quantum) | "quantum dots" for displays/LEDs, quantum wells in ordinary lasers, post-quantum cryptography (→ cybersecurity) |
| `cybersecurity` | protecting systems/data: encryption, authentication, access control, intrusion/malware detection, secure hardware, privacy-enhancing tech, blockchain security | generic user login screens as a minor step, payment UX without security content |
| `autonomous_uxs` | self-driving / driver-assistance with autonomous control, drones/UAVs, uncrewed ships/subs/ground robots, autonomy software, HD maps | conventional cruise control, remote-controlled toys, industrial robot arms (those are robotics, already in 6.1) |
| `hmi_xr` | AR/VR/mixed reality, head-mounted displays, gesture/gaze interfaces, brain-computer interfaces, neurotechnology | ordinary touchscreens, keyboards |
| `directed_energy` | high-energy lasers or microwaves used as weapons or for countermeasures, particle-beam systems | industrial/medical lasers, laser printers, LiDAR |
| `hypersonics` | vehicles, propulsion (scramjets, ramjets), materials/thermal protection, guidance, or defence for flight ≥ Mach 5 | supersonic commercial jets < Mach 5, ordinary rockets unless hypersonic glide/re-entry is central |
| `pnt` | GNSS/GPS receivers, alternative navigation (inertial, celestial, signals of opportunity), precise timing, anti-jamming/spoofing | apps that just display a location |
| `advanced_computing` | HPC/supercomputing, data-centre hardware and cooling, novel architectures (neuromorphic, in-memory, AI accelerators), edge computing hardware | generic software running on a server |
| `space` | spacecraft, satellites, launch vehicles, in-space servicing/manufacturing, space propulsion and power | ground-only satellite TV receivers |
| `gas_turbines` | gas turbine engines and components (aero, marine, industrial): blades, combustors, hot-section materials, engine control | steam turbines, wind turbines |

Calibration examples (fill in 2–3 per tag from the hand check before the full batch).
