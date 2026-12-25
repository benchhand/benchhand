# dynamics-mujoco

The dynamics provider. It serves one hook, `dynamics/hold`, and runs one motion case of the record with [MuJoCo](https://github.com/google-deepmind/mujoco), through `mujoco-core` pinned to exactly 4.2.0 (Apache-2.0; design-v8.8 M6.9b; O29 (c)). A drift is a measurement. It is never a verdict: the host judges it against the requirement's limit (`motion.hold`). It is never clearance evidence either, and no collision check reads it.

- **Input:** `DynamicsHoldInput` with its `bodies` (provider protocol 2.18.0). It holds every joint of the scene with the case's start pose, friction and damping for it, plus gravity, `duration_s` and the payloads. It also holds each part occurrence's world placement at nominal, its mass, its centre of mass and its inertia tensor about that centre, as the kernel's `mass_props` gives them.
- **Output:** `DynamicsHoldOutput`: one drift for each held joint, in the request's joint order, in degrees for a revolute joint and mm for a prismatic one. A drift is the largest distance from its start the joint reached over the case.

## The model

`src/benchhand_dynamics_mujoco/scene.py` builds the model with MuJoCo's `MjSpec`:

- **Joints.** The joint table is read as the kernel's Pinocchio model reads it (`providers/kernel/src/benchhand_kernel/kinematics.py`). An occurrence rides on the nearest joint whose `child` is the occurrence or holds it, and a fixed joint's child rides on whatever its parent rides on. Each moving joint is one body, nested under the body of the joint its parent rides on.
- **Held joints.** A held joint is a hinge or a slide at its world pivot and axis. It has its `friction_nm` as MuJoCo's dry friction (`frictionloss`) and its `damping`, and no limit: a range is a joint's travel, not a stop, so only the declared friction holds it. Every other moving joint is welded at its `start`.
- **Masses.** A body's mass is the masses of the occurrences and payloads that ride it. Each occurrence brings its mass at its centre and its own inertia tensor about that centre, which the kernel measures from the solid (OCCT's matrix of inertia) times its density; each payload is a point mass. A solid's own inertia matters: two links on one axis that weigh the same at the same lever turn apart when their inertias differ. A drift is a measurement of the model it was sent. It doesn't bound the real part's drift. The host judges whether the masses can be trusted: an FDM part's volume times density is only an estimate, since its infill makes it lighter, and opposing loads mean a heavier part can hold a joint that a lighter one lets move. So a case where such a part moves earns no `pass` (`motion.mass_estimated`, in `packages/benchhand-core/src/benchhand_core/checks/motion.py`).
- **The run** (`run.py`). Contacts are off. The run takes the fewest equal steps of at most 0.5 ms that end at `duration_s`, so no sample lies past the duration, with MuJoCo's RK4 integrator. MuJoCo's dry friction is a soft constraint, which lets a joint creep under a load it holds; 20 no-slip iterations after each step remove that creep, so a joint whose friction exceeds its load holds still. The run is single-threaded, since every thread pool is pinned to one thread before numpy loads (`__main__.py`) and MuJoCo steps one `MjData` on the calling thread. Nothing in it is random, so one input gives the same drift on one host every time.
- **The bound.** A request's work stops after 240 s of wall time, below the host's default hook deadline of 300 s, and answers `fail` with the reason `motion.timeout` and no output. The one deadline starts before the scene is built and is read again after the first `mj_forward`, after each checkpoint and before the output is returned. The core records `motion.timeout` for it, and for a host deadline that passes first. An hour of a one-joint case takes about 75 s.

The provider refuses a request with `invalid-params` before any run when the input breaks `DynamicsHoldInput`, names no `bodies` or has a body without `inertia_g_mm2`. It also refuses a scene the model can't be built from: a body or a joint named twice, a joint whose `parent` or `child` names no body, a child two joints share, a loop through the joints, an axis of zero length, a placement that isn't rigid, an inertia no solid has, a body that moves with a principal moment of inertia that isn't above 0 (six zeros would turn a solid as a point; a payload stays a point, as the record models it), a payload on an occurrence that is no body, or a model MuJoCo won't compile. A run that MuJoCo didn't take as asked is `internal-error`, with no drift: a `qpos` or `qvel` entry that isn't finite, a warning it counted (it resets the data after a bad position, velocity or acceleration, and a reset pose is no drift), or a clock that isn't finite, doesn't move past the time before the step, or doesn't read the steps taken. The provider takes one request at a time, and reads and writes no file.

## Why its own package

MuJoCo brings its own native library. This folder is its own uv project with its own `uv.lock`, outside the root workspace, so it enters no other environment. It needs `mujoco-core`, the simulator and its Python bindings. The `mujoco` meta-package adds the GLFW viewer, PyOpenGL and MuJoCo Studio, which a headless run doesn't use. No package in the lock is GPL.

`NOTICE` names MuJoCo, its version and its licence. The wheel carries it as a licence file (`license-files` in `pyproject.toml`).

The cp313 wheels of `mujoco-core` 4.2.0 are 10.0 MB on Linux x86_64 (manylinux_2_27/2_28), 9.3 MB on Linux aarch64 and 7.8 MB on macOS arm64.

## Layout

- `packages/benchhand-core/src/benchhand_core/providers/builtin/dynamics-mujoco/benchhand-provider.toml`: the manifest, package data of `benchhand-core`. Its command is `python -m benchhand_dynamics_mujoco`, and its environment is `uv` with a hashed lock. The host builds that environment only when a build sends a motion case.
- `requirements.txt` beside the manifest: the lock it names, written by `lock.py` from `uv.lock`, as `topopt-scikit`'s is (`providers/topopt-scikit/README.md`, Layout).
- `packages/benchhand-core/src/benchhand_core/kernel/motion_stage.py`: the core's side. A build with motion cases asks `kernel-build123d` for every part's mass and inertia (`mass_props` with `inertia`, from its verified STEP and its density: the part's own `density_g_cm3`, else its material's). It then sends each case the scene's bodies. A version with no motion case leases neither provider.
- `tests/`: the provider process through the conformance kit, against closed-form answers. A 10 mm cube on a horizontal arm drifts by half of (m g L - f) / (m L^2 + m a^2 / 6) times t squared. A vertical slide drifts by half of (g - f/m) times t squared. The suite also covers a hold, damping, a welded joint's pose, a payload, two coaxial links whose inertias set the second joint's drift, a duration shorter than a step, a reset MuJoCo makes after a bad velocity, a clock that isn't finite or stands still, a moving body with a point's inertia, the time bound in the first pass and the last checkpoint, the refusals, two identical runs, and the notice in the installed distribution.
- `host_tests/`: in the root workspace, `tests/fixtures/lamp-fdm-motion` built twice through the host this checkout's `benchhand` makes. The real kernels build the parts and give their masses, and this provider runs the head-reach case from its shipped lock.

## Tests

```sh
task provider-dynamics-mujoco
```

Each provider test starts the provider, so it takes about 1.5 s. The host tests build the kernel and MuJoCo environments from their locks and the lamp on the real kernel, which takes over 10 minutes on a cold cache. CI runs both in the heavy tier only (`provider-conformance` in `ci.yml`).

## Bumping mujoco-core

1. Read MuJoCo's changelog between the pinned release and the new one. Look for changes to `MjSpec`, joint `frictionloss`, `damping`, `noslip_iterations` and the RK4 integrator.
2. In `pyproject.toml` and `NOTICE`, change `4.2.0` to the new version. `git grep -n '4\.2\.0' providers/dynamics-mujoco` lists the other places that name it.
3. Run `uv lock --project providers/dynamics-mujoco`, and check that the lock holds no GPL package.
4. Run `uv run --project providers/dynamics-mujoco python providers/dynamics-mujoco/lock.py`.
5. Run `task provider-dynamics-mujoco`.
