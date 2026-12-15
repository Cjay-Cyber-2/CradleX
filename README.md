# CradleX

**Every beginning matters.** *When power fails, care continues.*

CradleX is a real-time safety controller for a newborn incubator, built on the
**QNX 8.0** microkernel. It keeps a (simulated) baby warm through the things that
actually go wrong in a neonatal ward: power cuts, a temperature probe that quietly
starts lying, a crashed heater driver, a crashed controller, and a runaway task
that floods the CPU.

> **Research prototype. Not a medical device.** CradleX runs against a simulated
> incubator and a simulated newborn. It has not been clinically validated and must
> never be connected to a real incubator or used for patient care. It does not dose
> oxygen or any drug, by design.

Built for the QNX Global Hackathon 2026, *Robotics & Medical* category.
Engineered in Nigeria · Powered by QNX.

---

## Why

Where the grid is unreliable, an incubator sees power cuts, generator switch-overs
and battery running low as part of a normal week. A premature baby cannot keep
itself warm, so the heater loop has to keep working through every one of those
events, and through software faults too. CradleX is an experiment in building that
loop the way safety-critical systems are built: small isolated processes, hard
real-time scheduling, and a supervisor that restarts anything that fails.

## What the demo shows

The whole scenario runs on **QNX 8.0 (x86_64) in QEMU**, started automatically by
the image. Each emergency is injected with a real QNX command:

| Scene | Injected with | What CradleX does |
|---|---|---|
| Power cut | `echo 'mains off' > /dev/cradle/fault` | Battery Guardian caps the heater, sheds the humidifier, predicts minutes of battery left |
| Generator | `echo 'generator on' > /dev/cradle/fault` | Normal care resumes, battery recharges |
| Drifting skin probe | `echo 'probe A drift' > /dev/cradle/fault` | Probe Sentinel spots it, quarantines probe A, keeps control on probe B + digital twin |
| Heater driver crash | `slay -s SEGV cradle-heater` | cradle-guard restarts it in milliseconds, controller reconnects, baby temperature unaffected |
| CPU flood | `cradle-hog 10` | Lower-priority busy threads on every CPU; the 50 Hz loop keeps its deadlines |
| Controller crash | `slay -s SEGV cradle-ctl` | Restarted controller resumes from its shared-memory checkpoint, quarantine remembered |

Every number shown in the video (restart times, jitter, missed deadlines, battery
minutes) is printed by the processes on the QNX target and read from the recorded
console log. Incubator time runs 30x faster than real time so a long night fits
into two minutes.

## Measured on QNX 8.0

From the run recorded in [`results/qnx80-x86_64-qemu-demo.log`](results/qnx80-x86_64-qemu-demo.log)
(QNX 8.0.0 x86_64, QEMU with KVM on a GitHub Actions runner, 2 CPUs, built and booted by
`.github/workflows/qnx.yml`, run 49442702769). Every figure below is printed by the CradleX
processes on the target; nothing is estimated.

| Measurement | Result |
|---|---|
| Baby core temperature inside 36.5–37.5 °C | 100 % of the run (36.98 to 37.01 °C over 46 incubator minutes) |
| 50 Hz control cycles / missed 20 ms deadlines | 4,608 / 0 |
| Worst scheduling jitter, whole run | 945 µs |
| CPU flood (busy threads on both CPUs at priority 15 for 10 s) | 0 missed deadlines, worst jitter 346 µs |
| Heater driver killed with SIGSEGV → back in service | 21.2 ms (old pid 311318 → new pid 446486) |
| Controller killed with SIGSEGV → back in service | 26.4 ms, resumed from a shared-memory checkpoint written 105 ms before the crash, probe quarantine kept |
| Longest pause in heater commands | 131 ms (the plant's watchdog limit is 300 ms; 0 watchdog trips) |
| Drifting skin probe caught | 3.3 s after the drift started (1.6 incubator minutes), probe quarantined, control continued on probe B + digital twin |

These are software measurements in an emulator, not clinical results.

## How it uses QNX

CradleX is five small processes. Each one is isolated by the microkernel, so a
crash in one cannot corrupt another.

```
                      cradle-guard  (SCHED_FIFO 45, supervisor)
             posix_spawn / waitpid -> pulse -> restart, "ready" pulses back
                 |                     |                         |
         cradle-plant           cradle-heater               cradle-ctl
   resource manager:            message-passing         50 Hz control loop
   /dev/cradle/hw   (devctl)    server "cradle_heater"  (timer pulses, FIFO 40)
   /dev/cradle/fault (write)  <- devctl --  ^  <-- MsgSend (TimerTimeout 4 ms)
   /dev/cradle/status (read)                |
   physics thread FIFO 35,     heater watchdog: no refresh for 300 ms = heater OFF
   simulated incubator + baby
```

| QNX feature | Where |
|---|---|
| Resource manager (`resmgr_attach`, `iofunc_*`, devctl, read, write) | `src/qnx/plant_main.c`: the incubator appears as `/dev/cradle/*`, like a real device driver |
| Synchronous message passing (`name_attach`, `name_open`, `MsgSend`/`MsgReceive`/`MsgReply`) | `src/qnx/heater_main.c`, `src/qnx/ctl_main.c` |
| Kernel timeouts on IPC (`TimerTimeout`) | `ctl_main.c`: a hung heater driver can never stall the loop |
| Periodic timer delivering pulses (`timer_create` + `SIGEV_PULSE`, `MsgReceivePulse`) | `ctl_main.c`: the control loop is driven by the kernel |
| Priority scheduling (`SCHED_FIFO`) and priority inheritance on IPC | all processes; see the priority table in `src/qnx/cradle_ipc.h` |
| Process supervision (`posix_spawn`, `waitpid`, pulses, restart-storm limit) | `src/qnx/guard_main.c` |
| POSIX shared memory checkpoint (`shm_open`, `mmap`) | `ctl_main.c`: controller crash recovery |
| System logging (`slog2`) | `ctl_main.c` |
| Fail-safe hardware-style watchdog | `plant_main.c` |

## The control software (portable C)

`src/core/` is plain C11 used both on QNX and in the Linux test harness:

* **Skin-servo PI controller** with anti-windup, the standard way infant incubators
  regulate heat, plus an air-temperature fallback mode.
* **Probe Sentinel**: a small neural network (6 inputs, 16 hidden, 4 outputs,
  ~180 weights, trained with `tools/train_sentinel.py` on simulated faults) that
  classifies each skin probe as healthy, drifting, stuck or spiking. It can only
  remove a probe from the vote. It never sets the heater. Hard range limits stay
  rule-based.
* **Digital twin** of the baby's temperature, used to judge which probe is lying
  when only two remain.
* **Battery Guardian**: on power loss caps the heater, sheds the humidifier and
  estimates battery minutes left from the measured load.

## Build and run

### Requirements

* **QNX SDP 8.0** (free non-commercial license: QNX Everywhere), toolchain
  `qcc -Vgcc_ntox86_64`
* **Target:** QNX 8.0 x86_64 in **QEMU**, image built with `mkqnximage`
  (also builds for `aarch64le`, e.g. Raspberry Pi 4)

### Build for QNX

```sh
source ~/qnx800/qnxsdp-env.sh
make -f Makefile.qnx                 # -> build/qnx-x86_64/
make -f Makefile.qnx ARCH=aarch64le  # -> build/qnx-aarch64le/
```

### Make a QEMU image and run the demo

```sh
bash scripts/ci/make-image.sh build/qnx-x86_64 ~/cradlex-image
python3 scripts/ci/boot_and_run.py ~/cradlex-image demo-run.log
python3 tools/render_video.py demo-run.log cradlex-demo.mp4   # the dashboard video
```

The narrated demo video (`media/cradlex-demo.mp4`) is drawn by
`tools/render_v2.py` from the same run log. Its voiceover is made with the open
Kokoro text-to-speech model (`tools/voice/`, run by `.github/workflows/voice.yml`
on the `voice-build` branch), and its music is synthesised from scratch by
`tools/music.py`, so the video uses no third-party audio:

```sh
python3 tools/music.py music.wav 200
python3 tools/render_v2.py demo-run.log VOICE_DIR music.wav cradlex-demo.mp4
```

Figures quoted in the video: newborn deaths in Nigeria, 39 per 1,000 live
births in 2024 (UN IGME, via UNICEF data); 2.3 million newborn deaths worldwide
in 2024, about 6,200 a day (UNICEF); only 40% of health facilities in
sub-Saharan Africa have reliable electricity (WHO fact sheet, *Electricity in
health-care facilities*, national surveys 2015 to 2022).

`mkqnximage --run` uses QEMU with bridge networking, so the host needs
`qemu-system-x86` and `bridge-utils` (`brctl`).

The image runs `/data/cradle/cradle-demo.sh` at boot. On any QNX 8.0 target you
can also copy `build/qnx-<arch>/*` to the target and run
`./cradle-demo.sh .` yourself, or start `./cradle-guard &` and inject faults by
hand with `echo ... > /dev/cradle/fault`.

### Continuous build on GitHub

`.github/workflows/qnx.yml` installs SDP 8.0 with the QNX Software Center command-line
tool (using the `MYQNX_USER` and `MYQNX_PASSWORD` repository secrets of a myQNX account
that holds a QNX 8.0 license), compiles with `qcc`, builds the QNX image with
`mkqnximage`, boots it in QEMU with KVM and runs the full demo on every push to `main`.
The console log of each run is attached to the workflow run as an artifact and
published to the `ci-results` branch.

### Linux test harness (no QNX needed)

```sh
make -f Makefile.host
build/cradle-sim --seconds 120 --scenario demo
```

## Limitations

* The incubator and the baby are a lumped thermal model, not a validated
  physiological model. Parameters are plausible, not clinical.
* The Probe Sentinel is trained only on simulated faults.
* No real hardware has been driven. The resource manager is where a real
  heater, probe and power board driver would go.
* Not a medical device; no regulatory work has been done.

## License

Apache License 2.0. See [LICENSE](LICENSE).
