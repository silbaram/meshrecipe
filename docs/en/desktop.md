# Verify a desktop package on Windows

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/assets/desktop/README.md)

Use the [game export guide](game.md) to prepare the desktop test package with the separate MR-Dev template. The [adapter sources](../../.agents/skills/meshrecipe/assets/desktop/) in the skill are only one part of the package.

## Run all three engines on an RTX 3070

1. Extract a fresh copy into a short path such as `D:\MR4`, separate from earlier test projects. Open the directory containing `Test-3070.cmd`.
2. Check the prerequisites below. Close the editors before starting the test.
3. Run `.\Test-3070.cmd`. The first run may download Unity packages, compile projects, and prepare shaders. Keep the test windows open and visible. After checking the files, the script runs Godot, Unity, and Unreal in order.
4. Follow progress in `Runs/verification.log`. A successful run ends with `All three engine tests passed`. Keep the entire `Runs` directory even if the run fails. You can share the diagnostic logs without sending the original projects.

### Prerequisites

The scripts check the default installation locations and known older paths on drive D. For other locations, set the environment variables below.

| Tool | Requirement | Path override |
| --- | --- | --- |
| Unity | 6000.7.0f1 with an active license | Set `MR_UNITY` to the full path to `Unity.exe`. |
| Unreal Engine | 5.5.4, Visual Studio 2022 with Game development with C++, and the Windows SDK | Set `MR_UE` to the `UE_5.5` directory. |
| Godot | 4.7.2 | If `Runtime` has no Godot executable, set `MR_GODOT` to the executable path. |
| Python | Unreal's bundled Python or Python 3.10+ on `PATH` | The scripts try Unreal's interpreter first. |

### Find the result

Open the latest `Runs/Summaries/<timestamp>/session.json`. The status `passed` means the session completed successfully. `failed` indicates a failure, and `running` can mean the session is still in progress or was interrupted. For a failure, read `engine`, `step`, `attempt`, and `error` first. Then open the log for that attempt, such as `Unity-1.log` for the first Unity run.

## What the tests cover

Each engine runs 16 combinations three times at 1920 × 1080. The tests use 1, 10, 50, and 100 copies in each of four modes — baseline, LOD, instancing, and LOD with instancing. Each run saves frame times and recalculates the 95th percentile (p95) and mean FPS. The summary reports medians over three runs and the range of p95 values. Compare matching scenes within the same engine.

- **Unity.** The placement settings apply to `Assets/Resources/MeshRecipeGenerated/Recommended.prefab`. `Validation.prefab` checks all four LODs and the parts. Verify whether the placement materials allow instancing and measure actual placement performance separately.
- **Unreal.** The test creates a new asset path, restarts the editor, and checks material slots, instancing, and four LODs. Inspect `fbx_diagnostics` in `Runs/Import/Unreal/material-usage.json` for remaining warnings. The benchmark uses a combined mesh, while part checks use separate meshes. Review the collision queries and four images in sequence — background, rest, rotation, and return. The single recommended placement run has its own `auto-result.json`.
- **Image comparisons.** Outside the timed samples, the test compares four pairs of images at matching camera positions and LODs. At both one and 100 copies, it compares `base` with `instanced` and `lod` with `combined`. With `--images`, each repetition checks file presence, resolution, and PNG integrity for 16 Godot, 28 Unity, and 43 Unreal images. The full session also checks 12 Godot quality images and one Unreal automatic placement image. Unreal compares the pixels in the background and motion captures to detect a missing model, a part that failed to move, or a failed return to the starting pose.

A memory reading of `-1` means the sample was unavailable. Test gameplay physics and performance in the shipping build separately.

## Run one engine or review an earlier session

Run the file check immediately after extraction. Once the projects exist, you can rebuild and benchmark one engine at a time. Set `--gpu` to match the device you are testing.

```powershell
.\Check.cmd --files
.\Check.cmd --run --engine Unity --gpu 3070 --repeat 3 --images
.\Check.cmd --run --engine Unreal --gpu 3070 --repeat 3 --images
.\Check.cmd --run --engine Godot --gpu 8060S --repeat 3 --images
```

To check recorded results and file hashes without starting any engine, run the following command.

```powershell
.\Check.cmd --images --gpu 3070
```

This checks the latest session that covers the requested engines and writes a separate result to `Runs/Reviews`. If you reran just one engine, specify it again with an option such as `--engine Unity`. Omit `--repeat` to use the recorded count.

The review cannot combine separate engine runs into a single pass, fall back past a more recent failed or interrupted session, or validate older results without a session record. If a build fails, read that engine's log before retrying. Keep copies of any edited prefabs outside the generated directory.
