# Lighting: match the reference image

There's no default lighting recipe. The lights are **derived from the environment's reference image** (`refs/reference.png`) and verified by **comparing the reference shot with the current scene**, rendered from `cam_reference`. The agent owns this phase: build, compare, adjust, repeat, then present the final comparison.

## 0. Backdrop: what's beyond the windows (⚙ `backdrop`, default `auto`)

Build this first: the view through the openings affects how the room reads and how bright the windows are.

1. **Look at every window and opening in the reference.** Blown-out, frosted or blind-covered? Then don't build a backdrop; just match the window brightness in the lighting. Otherwise note what's visible and how far away it is.
2. **Build only the layers that show:**

   | Layer | Distance | How |
   | --- | --- | --- |
   | **Near** | 0–5 m | Real geometry, modelled like any asset: the outside window frame and ledge, neighbouring walls, roof edges, railings. Anything that shifts noticeably against the window frame. |
   | **Mid** | 5–50 m | `add_card(image, distance, height, offset)`: flat image cards with transparency (building fronts, tree lines), at different depths for parallax. |
   | **Far** | 50 m+ | `add_backplate(image, target=<window glazing object>, distance)`: one emissive image plane filling the whole view through the window from `cam_reference`, or the world HDRI when it matches. |

3. **Backdrop images:** if the reference is a real photo, use or extend what it shows through the window. Otherwise generate them (⚙ `image_generator`) to match the reference's time of day, weather, haze, perspective and lens. Save them to `refs/backdrop/` and note their source in `refs/README.md`.
4. **Don't let them light the room.** `backdrop.py` makes them visible to the camera, through glass (transmission) and in reflections (glossy), but invisible to diffuse light and casting no shadows. The sun or sky and the room's lights do the real lighting. Use `light_the_scene=True` only if the reference clearly shows light bouncing in from the view itself.
5. **Brightness:** set each layer's emission strength so the window matches the reference's brightness in the comparison (`compare_to_reference("backdrop_###")`). Distant layers are usually hazier, lower in contrast and slightly bluer.
6. **Check that the fakes don't show:** look at the close-up and angled views too. Cards shouldn't reveal their edges, stretch, or line up flatly with the window frame.
7. **For Unreal:** backplates and cards become unlit (emissive) materials that don't cast shadows; note their distances and strengths in `brief.md`.

## 1. Read the reference

Before placing any light, write a short lighting read of the reference in `brief.md` ("Lighting read"):

| Question | Note |
| --- | --- |
| **Key light** | What is the main source (sun, sky, window, overhead fixture, lamp, screen, fire, neon…)? Where is it, judging by shadow direction, highlight position and falloff? |
| **Shadow quality** | Hard or soft edges, which tells you the source size and distance. |
| **Colour** | Colour of the key, the fill and the shadows (e.g. warm key with cool shadows). Separate light colour from surface colour. |
| **Contrast & exposure** | How dark the shadows are relative to the lit areas; overall brightness; whether highlights clip. |
| **Fill & bounce** | How much ambient or bounced light lifts the shadows, and from which side. |
| **Practicals** | Visible light sources in frame, and their brightness relative to the key. |
| **Atmosphere** | Only if the reference shows it: haze, fog, light shafts, dust, rain. Don't add any atmosphere the reference doesn't have. |
| **Lens & grade** | Depth of field, bloom or glare, vignette, grain and overall grade, if visible. |

Mark each line **observed** or **assumed**. A generated concept image may contain physically inconsistent light; match its overall impression and note what you couldn't reproduce.

**The key light line is written early, at phase 1**, and a provisional key is placed from it ([PIPELINE.md](PIPELINE.md#1-base-layout--reference-camera) step 6), so materials and assets are judged under roughly the final light direction. This phase completes the read and refines that light; it doesn't start from nothing.

**Measure the reference too** (background in [lessons.md](lessons.md)). Alongside the read, record a few whole-frame numbers taken from `refs/reference.png`, and take the same numbers from each comparison render:

| Number | What it tells you |
| --- | --- |
| Lit-to-shadow ratio (median lightness of the directly lit areas ÷ median of the shadowed areas) | Key-to-fill contrast |
| Share of the frame in shadow | Whether the light direction and the shadow shapes are right |
| Median lightness, darkest 1 %, brightest 1 % | Exposure and range |
| Share of clipped white and of near-black pixels | Highlight roll-off and crushed shadows |
| Mean colour of the lit areas and of the shadowed areas | Key colour against fill colour |

These numbers point at what to change next; they don't pass the gate. The per-object check and its read still decide, and near enough is enough. A generated concept's numbers may be physically impossible: note that and match the impression.

## 2. Build the lights

- Start from the read: key first, then fill/bounce, then practicals, then atmosphere (only if observed), then the grade.
- Use physically plausible units and sources: a sun lamp plus sky/HDRI for daylight, area lights for windows and soft sources, emissive materials plus lights for visible practicals, IES profiles where a fixture's pattern matters.
- Keep all lights in `60_Lighting`, named by role (`light_key_window`, `light_fill_bounce`, `light_practical_lamp01`).
- **Give each role its own light layer.** Put the key, the fill/sky, and the practicals with their emissive materials each in a Cycles light group (`view_layer.lightgroups`, then `lightgroup` on each light, emissive object and the world), named `key`, `fill`, `practicals` (add more only when a source needs balancing on its own). One Cycles render then holds one image per group in a multilayer EXR, and their sum is the full picture. Light groups are a Cycles feature; EEVEE previews don't have them. This hasn't been run in this workflow yet: check the property names against the bundled API docs on first use.
- ⚙ `renderer` (default `cycles-final+eevee-preview`): EEVEE for fast iteration comparisons (fine through the MCP), Cycles for the final comparison and final renders, **always on the GPU and through the background render queue** (`save_render_snapshot` → `sensei/scripts/render_queue.py`) so the live session isn't blocked.

## 3. Compare and iterate

Render from `cam_reference` with `compare_to_reference(label="light_###")` (see [../scripts/blender/reference_compare.py](../scripts/blender/reference_compare.py)). Inspect the side-by-side and the overlay, and check in this order:

1. **Direction:** shadows fall the same way and highlights sit on the same surfaces.
2. **Shadow quality:** edge softness matches.
3. **Key-to-fill contrast:** shadow depth matches.
4. **Colour:** the key, fill and shadow colours match.
5. **Exposure:** overall brightness and the highlight roll-off match.
6. **Practicals and atmosphere:** these match only what the reference shows.
7. **Grade:** the final look matches.

8. **Per-object:** run the [per-object check](PIPELINE.md#per-object-check) (`compare_objects`) on the comparison render and write the read line per object. Look first at the **neutral-coloured objects** (anything white, grey or unpainted: trim, plaster, plastics, stone, pale fabrics): they show the light's colour and exposure without a material in the way. If they all lean the same way (warmer, darker), fix the white balance, exposure or light colour, not their materials.

**Balance without re-rendering.** When the difference is only how strong or what colour a source is (points 3 to 5), don't render again: recombine the light layers of the last Cycles render with a new gain and tint per group, compare that, and repeat until it matches. Another AI-built scene did this in about 15 seconds against a 4-minute render. Rules that keep it honest:

- The layers must add up to the combined image (the recorded difference there was 0.0027). If they don't, a light or emitter has no group.
- **Write the result back into the scene:** multiply each light's strength and colour by its group's final gain and tint, reset the gains to 1, and render the final comparison from the scene itself. The lights, not a compositor setup, are what the lighting lock and the Unreal rebuild record.
- Direction, size, position and shadow softness can't be rebalanced. Changing those needs a new render.

Change one thing per iteration, and log each one in `log.md` (what was off → what changed → result). Stop when the comparison is near enough on all eight points (close to the target, not identical), or when the remaining difference comes from the reference itself (e.g. a generated concept's impossible light); note that.

**Fix problems where they are:**

- **Never use lighting to hide a mistake.** Darkness, haze, depth of field, vignette or cropping must not cover a layout, model, placement or texture problem. If a flaw shows, fix the flaw. Use these effects only as far as the reference shows them.
- **Materials are locked by now** (set at the dressed-scene gate). If an object only matches with a material change, say so to the user (ask with `stop-all`; log and flag with `never-stop`); don't retune it quietly.
- **Lights inside or behind objects** follow the object's [material class](PIPELINE.md#material-classes) (a light inside a translucent shade, an emitter around a bulb, a light outside glazing).
- **Fix an overlit (or underlit) object at its light, not across the whole scene.** Move, resize, dim, aim or flag the light that hits it, or exclude the object from that light (light linking). Lowering the exposure or the key for the whole frame to calm one hot spot changes everything else that already matched.

## 4. Deliver

- **User review of the lit scene** first ([PIPELINE.md](PIPELINE.md) phase 8): send the lit comparison, the per-object sheet, close-ups and a low angle, and wait for approval (⚙ `review_mode`) before any final render or Unreal work.
- **Set the lighting lock** on approval ([PIPELINE.md](PIPELINE.md#approval-locks)): the approved comparison is its evidence render. From here on, asset or dressing fixes must not change the lights, exposure, look or grade unless the user asks.
- Final Cycles comparison: `renders/compare/final_*.png`, rendered as a background job (`save_render_snapshot("final")`, then `python sensei/scripts/render_queue.py <snapshot> --label final --mode compare --engine CYCLES --samples <n>`).
- The final render from `cam_reference`, plus any extra cameras or lighting variants **only if the brief asks for them**: `renders/<env-id>_<camera>_v###.png`.
- Record the lighting setup in `brief.md` (every source with its type, position/direction, colour, intensity; exposure; atmosphere if any; grade). The Unreal phase rebuilds its lighting from this and matches it to the final Blender render ([PIPELINE.md](PIPELINE.md) phase 9).
