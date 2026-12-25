# dynamics-mujoco

The dynamics provider. It serves one hook, `dynamics/hold`, and runs one motion case of the record with [MuJoCo](https://github.com/google-deepmind/mujoco), through `mujoco-core` pinned to exactly 4.2.0 (Apache-2.0; design-v8.8 M6.9b; O29 (c)). A drift is a measurement. It is never a verdict: the host judges it against the requirement's limit (`motion.hold`). It is never clearance evidence either, and no collision check reads it.

- **Input:** `DynamicsHoldInput` with its `bodies` (provider protocol 2.16.0). It holds every joint of the scene with the case's start pose, friction and damping for it, plus gravity, `duration_s` and the payloads. It also holds each part occurrence's world placement at nominal, its mass and its centre of mass, as the kernel's `mass_props` gives them.
- **Output:** `DynamicsHoldOutput`: one drift for each held joint, in the request's joint order, in degrees for a revolute joint and mm for a prismatic one. A drift is the largest distance from its start the joint reached over the case.

## The model

`src/benchhand_dynamics_mujoco/scene.py` builds the model with MuJoCo's `MjSpec`:

- **Joints.** The joint table is read as the kernel's Pinocchio model reads it (`providers/kernel/src/benchhand_kernel/kinematics.py`). An occurrence rides on the nearest joint whose `child` is the occurrence or holds it, and a fixed joint's child rides on whatever its parent rides on. Each moving joint is one body, nested under the body of the joint its parent rides on.
- **Held joints.** A held joint is a hinge or a slide at its world pivot and axis. It has its `friction_nm` as MuJoCo's dry friction (`frictionloss`) and its `damping`, and no limit: a range is a joint's travel, not a stop, so only the declared friction holds it. Every other moving joint is welded at its `start`.
- **Masses.** A body's mass is the masses of the occurrences and payloads that ride it, each a point mass at its centre. The kernel's part mass is volume times density, an upper bound for an FDM part. A point mass has no rotational inertia of its own, so a body turns at least as fast as the solid would under an unbalanced torque, and a drift errs high, toward `fail`.
- **The run** (`run.py`). Contacts are off. The timestep is a fixed 0.5 ms, with MuJoCo's RK4 integrator. MuJoCo's dry friction is a soft constraint, which lets a joint creep under a load it holds; 20 no-slip iterations after each step remove that creep, so a joint whose friction exceeds its load holds still. The run is single-threaded, since every thread pool is pinned to one thread before numpy loads (`__main__.py`) and MuJoCo steps one `MjData` on the calling thread. Nothing in it is random, so one input gives the same drift on one host every time.
- **The bound.** A run stops after 240 s of wall time, below the host's default hook deadline of 300 s, and answers `fail` with the reason `motion.timeout` and no output. The core records `motion.timeout` for it, and for a host deadline that passes first. An hour of a one-joint case takes about 75 s.

The provider refuses a request with `invalid-params` before any run when the input breaks `DynamicsHoldInput` or names no `bodies`. It also refuses a scene the model can't be built from: a joint whose `parent` or `child` names no body, a child two joints share, a loop through the joints, an axis of zero length, a placement that isn't rigid, or a payload on an occurrence that is no body. A run whose joint values stop being finite is `internal-error`. The provider takes one request at a time, and reads and writes no file.

## Why its own package

MuJoCo brings its own native library. This folder is its own uv project with its own `uv.lock`, outside the root workspace, so it enters no other environment. It needs `mujoco-core`, the simulator and its Python bindings. The `mujoco` meta-package adds the GLFW viewer, PyOpenGL and MuJoCo Studio, which a headless run doesn't use. No package in the lock is GPL.

`NOTICE` names MuJoCo, its version and its licence. The wheel carries it as a licence file (`license-files` in `pyproject.toml`).

The cp313 wheels of `mujoco-core` 4.2.0 are 10.0 MB on Linux x86_64 (manylinux_2_27/2_28), 9.3 MB on Linux aarch64 and 7.8 MB on macOS arm64.

## Layout

- `packages/benchhand-core/src/benchhand_core/providers/builtin/dynamics-mujoco/benchhand-provider.toml`: the manifest, package data of `benchhand-core`. Its command is `python -m benchhand_dynamics_mujoco`, and its environment is `uv` with a hashed lock. The host builds that environment only when a build sends a motion case.
- `requirements.txt` beside the manifest: the lock it names, written by `lock.py` from `uv.lock`, as `topopt-scikit`'s is (`providers/topopt-scikit/README.md`, Layout).
- `packages/benchhand-core/src/benchhand_core/kernel/motion_stage.py`: the core's side. A build with motion cases asks `kernel-build123d` for every part's mass (`mass_props`, from its verified STEP and its material's density). It then sends each case the scene's bodies. A version with no motion case leases neither provider.
- `tests/`: the provider process through the conformance kit, against closed-form answers. A point on a horizontal arm drifts by half of (m g L - f) / (m L^2) times t squared, within 0.03 %. A vertical slide drifts by half of (g - f/m) times t squared. The suite also covers a hold, damping, a welded joint's pose, a payload, the time bound, the refusals, two identical runs, and the notice in the installed distribution.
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
