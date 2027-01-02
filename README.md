# Stereo Studio

A Windows desktop app for turning a 2D movie into a stereoscopic MKV, M2TS or MP4. The native WPF interface drives an isolated Python worker. The desktop app runs locally.

After camera alignment, nearby frames from the same shot are checked for a clear view of the background. Fine strands around the crown, sides and lower hairline are added only where the background and motion agree. Existing opaque areas are preserved. The normal mask remains in place where there is little contrast, no clear background or unreliable motion. This adds render time and selects separate checkpoints.

## Start here

For the desktop application, extract the complete **Stereo Studio 0.9.14 Windows x64** release. Each installation folder remembers its own settings and batch preview. A new copy ignores the old shared profile. To reuse an installed engine, select its folder on **System**.

Source builds use the same files. To enable optional multiview setup in a source build, copy `renderer/multiview-encoders.zip` from the matching release before running setup, or clear **Include H.264 MVC and MV-HEVC tools**. Standard packed formats need only the core runtime.

1. From the repository root in Windows PowerShell, run `.\Studio\Build.ps1` to compile the app with the 64-bit .NET Framework compiler. Skip the build if using a Windows package that already contains the executable.
2. Open **System**. For a new setup, choose an empty writable folder, select **Auto-install dependencies** and review the download confirmation. For an existing trusted engine, select the folder containing `venv`, `models` and `ProPainter`, then click **Check dependencies**.
3. On **Convert**, select a source and an output folder. Render a short preview and inspect **Batch preview** before starting a full conversion.

Automatic setup is opt-in. It installs private Python 3.11, CUDA-enabled PyTorch, the media packages, StereoGraft and ProPainter, then downloads and checks the models. Allow several GB of downloads and extra space for rendering. Use **Stop setup** to stop at a safe point. Choose the same folder to retry. Windows, .NET Framework 4.8 and NVIDIA drivers require separate setup. Review the upstream terms, including noncommercial restrictions for DA3 Large and ProPainter, in the [Windows setup guide](Studio/Setup.txt).

## Output type and resolution

Choose **Output type** on **Convert**, then pick a **Resolution**. Only matching choices appear. The app remembers the selected profile. New installations and **Restore defaults** use **SBS → 1080p Half**. Each profile has its own checkpoints. Existing profiles keep their identifiers.

| Output type | Resolution | File and layout | Stored per eye |
| --- | --- | --- | --- |
| SBS | 1080p Half | MKV 1920 × 1080 | 960 × 1080 |
| SBS | 1080p Full | MKV 3840 × 1080 | 1920 × 1080 |
| SBS | 4K Half | MKV 3840 × 2160 | 1920 × 2160 |
| SBS 180 | HD or 4K | MP4 1920 × 960 or 3840 × 1920 | 960 × 960 or 1920 × 1920 |
| SBS 360 | 4K | MP4 3840 × 1920 | 1920 × 1920 |
| Top and Bottom | 1080p Half | MKV 1920 × 1080 | 1920 × 540 |
| Top and Bottom | 1080p Full | MKV 1920 × 2160 | 1920 × 1080 |
| Top and Bottom | 4K Half | MKV 3840 × 2160 | 3840 × 1080 |
| Anaglyph Red/Blue | 1080p or 4K | MKV 1920 × 1080 or 3840 × 2160 | Red left, blue right |
| Anaglyph Red/Cyan | 1080p or 4K | MKV 1920 × 1080 or 3840 × 2160 | Red left, green and blue right |
| H.264 MVC | 1080p | M2TS, base and dependent streams | 1920 × 1080 |
| SVAF 2ES (Experimental) | 720p or 1080p | MP4, two AVC tracks | 1280 × 720 or 1920 × 1080 |
| MV-HEVC (Experimental) | 1080p or 4K | MP4, two HEVC views | 1920 × 1080 or 3840 × 2160 |

Packed and per-eye dimensions appear just below the format selectors. Adjust foreground and background separation in **Stage settings → Depth & convergence**.

**Render quality** appears for 4K outputs. Hover over each option to compare detail, background repair and processing time. The selected output controls rendering. Changing the source does not switch modes. Full SBS and Full Top and Bottom are 1080p per eye and use unusual frame shapes. Check a preview on your player first.

- **Native 4K** is the default for 4K outputs. Both eyes are projected at 3840 × 2160 before packing. A 4K Half-SBS file still stores 1920 × 2160 per eye. An HD source limits the available detail.
- **Native 4K Fast** keeps the same UHD projection, matte refinement and background samples from neighboring frames. ProPainter uses one 960 × 540 view per frame in each group that still needs repairs. This saves inference work, though newly generated areas can look softer. Direct matches are restored at their original UHD coordinates after interpolation.
- **Upscale HD** projects at 1920 × 1080 before resizing. This faster option can resume earlier upscaled 4K jobs.

All three choices have separate checkpoints. The last choice is remembered. Both native modes keep source color and stereo projection at UHD resolution. Depth, face detection and motion analysis use lower-resolution inputs. Separation controls use 1080p-equivalent pixels to preserve relative depth. In **Native 4K**, ProPainter processes overlapping 960 × 544 source-resolution tiles where neighboring frames leave gaps. **Native 4K Fast** processes the reduced image once per temporal window, skipping windows with no unresolved gaps. The final blend is restricted to the exposed background. Neither mode changes the stored resolution of the selected profile.

Native batches are capped at 800 frames. Reserve about 80 GiB of working space for SDR or 125 GiB for HDR10, plus room for parts and the final video. Timings from similar jobs help estimate the first batch. Scenes with many exposed edges can take considerably longer.

**SBS 360**

Use a monoscopic equirectangular panorama covering the entire sphere. When a 2:1 source has full spherical projection metadata, a notice appears above the source field and SBS 360 is selected automatically. You can still switch formats. For untagged panoramas, choose SBS 360 manually. A 2:1 frame alone cannot identify a panorama. Use SBS 180 for ordinary flat footage.

Depth is estimated across six overlapping views and blended around the sphere. The renderer varies horizontal separation with distance up to 1.35°, reduces it near the poles and softens it during detected dissolves. It uses the original panorama across the wraparound seam. Flat-video edge extensions, foreground repair and subtitle burn-in are unavailable in this mode.

SBS 360 writes a 3840 × 1920 MP4 at the source frame rate. Each eye occupies 1920 × 1920 pixels and expands to a full panorama in the player. Select 360° equirectangular and Left | Right. The automatic filename ends in `_SBS_360.mp4`. Players that do not infer projection from the name need manual selection.

Open **Batch preview → Stages** after a new SBS 360 batch finishes. The six panels show the original panorama, the six views used for depth estimation, radial depth, eye separation, the wraparound seam and the encoded pair at the same point in time. Lighter depth values indicate closer objects. The heatmap uses a fixed scale from 0° to 1.35°. In each seam crop, the two markers point to the join behind you. Choose Enlarge to inspect both eyes. Previously saved previews keep their original layout.

The fixed video profile uses H.264 NVENC, BT.709 SDR, CQ 16, a 24 Mbps target and 35 Mbps maximum. Color and scene-cut controls still apply, including HDR to SDR conversion for supported HDR sources. Audio options are shared with SBS 180. Silent sources remain silent.

**SBS 180**

Choose SBS 180 on Convert, then choose 4K (3840 × 1920) or HD (1920 × 960). Adjust stage settings opens Stereo & encoding, where Horizontal field of view sets the width of the original image in the headset. Start at 100°. Lower it for a smaller picture or raise it for a wider one. The range is 65° to 120°.

Stereo Studio projects each eye onto a 180° equirectangular view. The field of view controls the original picture independently of edge treatment.

- Natural fade (default) gently darkens the inside of the frame to black. It adds no new picture area.
- Blurred extension spreads the colors near the edges into a soft, shared border. It needs no additional AI pass.
- AI extension uses ProPainter to generate a shared border. It tracks motion in the captured image and blends nearby frames adaptively to reduce shimmer. The filter resets at scene cuts. It uses extra time and scratch space. Generated detail may still move or soften.

Both extensions fade to black. Try a short preview before rendering a long video.

Open the MP4 with a VR player. HD and 4K SBS 180 default to NVENC H.264, BT.709 SDR and Dolby Digital up to 5.1. For an HDR-capable player, select Preserve source HDR under Stage settings → Color & scene cuts → SBS 180 HDR output. This switches compatible HDR10 video to HEVC Main 10. SBS 180 remembers its color output, encoder and audio mode separately from other layouts. Select 180° equirectangular and side by side, left eye first. Each eye is square. The filename ends in `_SBS_180` by default. The file carries a stereo marker and does not include camera mesh metadata. If the player shows two curved images, set the projection and layout manually.

**Anaglyph playback** uses red over the left eye and the matching blue or cyan filter over the right. Play in ordinary 2D mode with TV 3D processing off. These are monochrome views combined into one color-filtered picture. The **Anaglyph** preview shows the encoded result. **Left eye** and **Right eye** show the projected views before filtering.


**Encoding** — MKVs default to NVENC H.264 at a target of 14 Mbps for 1080p Half and 1080p anaglyph, and 28 Mbps for Full and 4K profiles. Multiview encoding uses the CPU after GPU rendering. MVC accepts progressive 23.976 or 24 fps. MVC and SVAF use CRF and a per-eye peak capped at 20 Mbps. MV-HEVC uses CRF alone. Copy compatible source tracks or choose stereo AAC. Their batch previews show the two projected inputs side by side. The final file is decoded for verification.

**Include H.264 MVC and MV-HEVC tools** is checked by default. On a working engine, **Auto-install dependencies** adds only missing multiview components under `stereo_tools`. The Windows package includes the two multiview encoders, their sources and build instructions in `renderer/multiview-encoders.zip`. Setup downloads tsMuxeR and edge264mvc from GitHub (about 2.4 MB total) and verifies the files. The [setup guide](Studio/Setup.txt) lists the versions and manual alternatives. MV-HEVC exports are ordinary stereoscopic MP4 files with no spatial camera metadata. MVC exports are transport streams for file playback. No disc authoring is performed.

## Folder layout

Keep these files and folders together. The runtime may also live on a different local drive.

```text
Stereo Studio.exe        Built Windows application
Studio/                  Interface, settings, Python bridge and setup guide
renderer/                Scheduler, environment checks and worker requirements
  engine/                Depth, matting, motion, repair, stereo and media workers
runtime/                 Local Python environment, models and scratch space
```

**Upgrading** · Build the new version in a clean folder and select your existing runtime in **System**. Reuse your presets. Existing installations of other tools do not need to change. Keep the old runtime and source available until any active job finishes.

## Adjusting the conversion

| Stage | What to tune |
| --- | --- |
| Color & scene cuts | HDR10 preservation, optional tone mapping, Reinhard luma curve and saturation, exposure, contrast, saturation, gamma, highlight compression and cut sensitivity |
| Face tracking | Detection interval and confidence filtering |
| Depth and convergence | Near and far separation, subject position, temporal stability, optional depth refinement |
| Foreground and gaps | Depth discontinuities, the occlusion mask and optional hair refinement |
| Camera alignment | Feature count and reprojection tolerance |
| Pixel recovery | Neighboring-frame search, color tolerance and motion rejection |
| ProPainter | RAFT flow iterations |
| Stereo and encoding | Edge correction, color spill, background blending, quality and bitrate |

The default settings use 12 px maximum near separation, 22 px maximum far separation and a 2.5 px target for tracked subjects at displayed HD resolution. Use **Stage settings** to save and load presets. Try a lower foreground value if close subjects look doubled.

**Depth refinement** is at the bottom of **Stage settings → Depth & convergence**. It is off by default. The five sliders above it always apply. Enable the extra pass to adjust depth for blue sky, refine depth along the existing foreground mask and smooth motion between frames. It adds processing time and temporary disk usage. The refinement runs during foreground preparation, before background repair and stereo projection. It uses the current foreground mask without changing how people or hair are detected. The batch preview shows the resulting depth map. Switching this option selects a separate set of render checkpoints. Older presets and Restore defaults use V9 Fast.

## Source and color

**Convert** reports dimensions, frame rate, duration, audio and video codecs, bitrate and color transfer. A bitrate marked **total** includes audio and container overhead. The app uses the video stream bitrate when available.

Compatible HDR10 sources retain HDR by default for SBS and Top and Bottom. For BT.709 output select **Convert to SDR** in **Stage settings → Color & scene cuts → HDR output**. HLG uses SDR output and assumes a 1,000-nit reference display. Choose a separate SDR or HDR10 source if Dolby Vision or ambiguous wide-gamut tags are detected.

## Tracks, subtitle depth and grading

Output filename follows the source name and selected 3D type. For example, a full SBS conversion of video.mkv becomes video[SBS 3D].mkv. Top and Bottom uses [TAB 3D]. MVC uses [MVC 3D].m2ts. Preview names include their start time and length. Type a custom filename to keep multiple versions or choose Auto to restore automatic naming. The extension follows the selected container. Changing the source restores automatic naming. Existing files are protected.

About displays the application version and rendering components. System contains the installer, dependency check and installation guide.

Video encoder appears next to Output filename for SBS 180 MP4 exports and for SBS, Top and Bottom and anaglyph MKV exports. NVENC (H.264) is the default. Choose x264 (H.264) or x265 (HEVC) for CPU encoding. All three still use CUDA for the stereo render. The CPU encoders use the quality slider as CRF and the displayed bitrate plus peak headroom as a ceiling. Lower CQ or CRF values target higher quality. Compare a short preview on your playback device before a long render. MVC, MV-HEVC and SVAF use their own video encoders.

Under Audio output, choose Copy selected for one source track or Copy all tracks to preserve the original audio streams in source order. Copy modes pass encoded packets through without remixing or re-encoding. The final check verifies the track count, codecs, channel counts and packet timestamps. MKV is recommended for mixed codecs. MP4 accepts only compatible tracks. MVC copying supports 48 kHz AAC, AC-3 and DTS including DTS-HD MA. M2TS packaging uses elementary streams, so track titles and individual timing offsets may change. Clips cut on audio packet boundaries. Allow extra space for multichannel tracks and check playback on the target device. If the container rejects a track, choose MKV, another track or AAC stereo.

SBS 180 defaults to Dolby Digital 5.1. Compatible AC-3 tracks are copied. Larger mixes are reduced to 5.1 and smaller mixes keep their channel count. New surround encodes use 640 kbps at 48 kHz. Dolby Digital does not preserve Atmos metadata. The Source audio label shows the planned output. Choose Auto to copy compatible AAC-LC or Dolby Digital up to 5.1 and MP3 mono or stereo at 32, 44.1 or 48 kHz. In Auto, other surround tracks, including TrueHD and DTS-HD, convert to 48 kHz Dolby Digital at 640 kbps with up to 5.1 channels. This loses height and object metadata such as Atmos. Other mono and stereo tracks convert to AAC at 128 or 192 kbps. Auto checks a short sample before rendering and can fall back to stereo AAC if surround conversion fails. The selected track and language stay the same. To avoid encoding when a compatible surround mix already exists, select that track. Copy selected and Copy all tracks force passthrough. Some players reject TrueHD in MP4. For other formats, Auto copies eligible AAC for packed MKV at the start of the source and otherwise converts the selected track to 48 kHz stereo AAC. AAC stereo forces conversion. Mute omits audio.

Subtitles are off by default. Select an embedded text or Blu-ray PGS track, or click File next to Subtitles to choose a UTF-8 SRT, ASS, SSA or WebVTT (.vtt) file. You can also drop the subtitle file onto Studio with or after the video. External times start at the beginning of the source video, including when rendering a preview. Choose Off to remove captions. Text is restyled as centered white captions with a dark outline. PGS retains its authored positions. Burned-in captions cannot be turned off during playback. Start at Screen (0). Closer gives positive separation and Behind gives negative separation, up to 12 pixels either way at a displayed eye width of 1920. The renderer scales the spacing to the stored eye width and holds it constant across cuts. The apparent distance also depends on screen size and seating position. Select a preview containing dialogue to check the result.

Every slider in Stage settings has an editable number. Click the value to select it, type a number and press Enter or Tab to apply it. Escape cancels. Hover over the field for its range and step size. Invalid entries show the limits on Enter and revert when focus leaves the field. Either a period or a comma works as a decimal separator.

Stage settings > Color & scene cuts lists General color adjustments, HDR output and Scene cuts. Switching HDR methods keeps general color adjustments and cut sensitivity unchanged. Save a preset to keep your settings.

Preserve source HDR is the default for 10-bit or higher BT.2020 PQ input on standard SBS and Top and Bottom layouts. SBS 180 defaults to SDR. Studio automatically uses x265 HEVC Main 10 in MP4 for SBS 180 and MKV for the other supported HDR layouts. The CPU encodes the video and the GPU still renders the views. Static mastering display and content light values are retained when present. They describe the source and are not remeasured after grading. The app previews are SDR. The original source is unchanged.

Select Convert to SDR under HDR output to use the tone mapping controls and your normal encoder choice. HLG, incompatible HDR inputs accepted by the decoder, anaglyph and dedicated multiview formats use SDR output. Dolby Vision input is unsupported. Dynamic HDR metadata is not preserved. Select Convert to SDR to resume an older tone-mapped PQ checkpoint with the same settings.

HDR to SDR tone mapping applies only to HDR videos. Reinhard starts with the former HD 100% curve and a saturation multiplier of 0.865. Drag one of the 13 points vertically or choose an input level and type its output to two decimal places. The slider and arrow keys also adjust the output. Moving a point up brightens that part of the image. The dashed line represents unchanged brightness. Black stays at 16 and white at 235. Each output stays between its neighbors to keep tones in order. Neutral gives a straight line and saturation of 1. Reset curve restores the default points and Reinhard saturation. Neither button changes the general grade or cut sensitivity. Older Reinhard presets import their curve points and saturation. Intermediate blends can differ slightly between points and saturation rounds to three decimals.

General color adjustments apply directly to preserved HDR10 in high precision. SDR exports apply them after any tone mapping. Positive exposure brightens the picture. Gamma above 1 lifts midtones. Highlight compression softens bright whites. General saturation multiplies the active method's saturation, so leave it at 1 to use the method's color unchanged.

Scene cuts controls transition detection for both HDR and SDR. Raise sensitivity to detect more cuts or lower it to reduce false cuts. Color adjustments do not affect cut detection.

Soft knee brightens HDR midtones. BT.2390 starts with automatic peak detection, a 100-nit target, Display 2.4, -0.4 EV before mapping and a separate saturation multiplier of 0.9.

[BT.2446 Method A](https://www.itu.int/dms_pub/itu-r/opb/rep/R-REP-BT.2446-1-2021-PDF-E.pdf#page=10) uses a 1,000-nit input and 100-nit output with brightness-dependent color correction. Studio converts the resulting SDR BT.2020 colors to BT.709. BT.2446 Brighter adds a one-stop display lift with a soft roll-off starting at 75% signal. The extra lift is a Studio adjustment. Compare these options on faces and dark scenes.

For HDR10 output, analysis uses a separate SDR image for cuts, face tracking, depth, matting and camera motion. Projection samples the high-precision PQ picture. Background recovery checks matches in SDR, then samples those positions in the original PQ frames. ProPainter uses an 8-bit PQ working image to synthesize missing regions. Directly matched HDR samples are restored after repair. Subtitles use a 203-nit reference white. SDR inputs bypass HDR mapping.

For BT.2390, Auto reads the first frame's mastering peak and falls back to MaxCLL (maximum content light level), then 1,000 nits. Prefer MaxCLL reverses the metadata priority. For HLG, both automatic choices use the 1,000-nit reference display. Fixed 1,000, 4,000 and 10,000-nit overrides are available. The same peak applies throughout the video and across resumed batches. The SDR target (80–300 nits) changes the roll-off, leaving the television's settings untouched. BT.709 uses the original encoding curve. Display 2.4 lifts dark tones using an approximate inverse display response. HDR exposure changes linear light before tone mapping. The regular Exposure slider adjusts the resulting SDR picture.

The [BT.2390 implementation](renderer/engine/bt2390.py) uses the PQ spline in [ITU-R BT.2390-8 §5.4.1](https://www.itu.int/dms_pub/itu-r/opb/rep/R-REP-BT.2390-8-2020-PDF-E.pdf#page=26) on the largest linear BT.709 channel, with matched black points and a shared gain for RGB. Output remains SDR. Previously saved presets and checkpoints retain their original mapping.

## Monitoring a render

**Batch preview → Compare** shows the processed source, depth map and expanded left and right views at the midpoint of the latest completed batch. The source includes any tone mapping and letterboxing. Lighter depth values are closer. Select a single view, the packed pair or **Stages** for the six-panel process view. Older external renders supply only the packed pair and eye views.

During batch processing, the upper bar shows current batch progress and the lower bar shows overall progress. Both show approximate remaining time and local finish time. Estimates start during scanning when the source frame count can be estimated, including for a single preview. The scan determines the actual frame and batch counts. HD, Native 4K and Native 4K Fast use separate timing histories from local jobs. Encoding samples also match the output profile and encoder. Live frame and tile progress refine the estimate. Scene complexity and GPU load can change it. The last 4% covers joining and verification. Estimates exclude USB transfers.

**Pause** takes effect at a stage boundary. Wait for the paused message before closing Studio. **Resume** appears when the source, runtime, range, audio, resolution and settings match a saved job. An external job is monitored read-only. The final video is published after timing, audio presence, stereo structure and frame counts are checked. Checkpoints and diagnostic frames stay under the runtime's `stereo_jobs` folder. Preferences stay under the current user's local application data folder. Local paths, logs and media should stay private.

## Compatibility and limits

- Windows x64 and .NET Framework 4.8, Python 3.11, NVIDIA CUDA and an FFmpeg build with the chosen encoder. Leave about 80 GiB for SDR or 125 GiB for HDR10 available for working files plus space for saved parts and final output.
- Progressive SDR or supported HDR sources with constant 23.976, 24, 25, 29.97 or 30 fps timing. Other aspect ratios are padded to fit.
- Packed H.264 or HEVC with the left eye on the left for SBS or on top for Top-and-Bottom. Choose one audio track, copy all compatible tracks or mute audio. Chapters are omitted. Subtitles can be burned into the two views.
- Estimated depth and reconstructed background can introduce artifacts. This is experimental software.

## Development

The desktop app and Python bridge share [Studio/settings.json](Studio/settings.json). Edit that file to change the defaults or limits. Rebuild the executable after edits so the embedded controls match the worker. The [scheduler](renderer/pipeline.py) runs scene detection and face tracking, then invokes six workers per batch. It checkpoints completed stages before moving on.

## External projects

The worker uses [StereoGraft](https://github.com/IsraelBenDavid/StereoGraft) depth helpers, [Depth Anything 3 Large](https://huggingface.co/depth-anything/DA3-LARGE), [Robust Video Matting](https://github.com/PeterL1n/RobustVideoMatting) and [ProPainter](https://github.com/sczhou/ProPainter). Each project and model has its own terms, including noncommercial restrictions for DA3 Large and ProPainter. Review the upstream terms before use or redistribution. Only process media you are allowed to use.
