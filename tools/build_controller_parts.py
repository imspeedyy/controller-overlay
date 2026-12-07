"""Build separate transparent input sprites from each controller shell image."""
import os
import sys
import json
import math
import shutil
import argparse
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

import overlay


TRIGGER_ARTWORK_OFFSETS = {
    "ps5-original": 7,
    "ps4-red-white": 11,
    "xbox-red-white": 8,
}


def build_dpad_backing(source, info, parts):
    alpha = source.getchannel("A")
    dpad_controls = Image.new("L", source.size, 0)
    for key, (x, y, _, _) in info["dpad"].items():
        sprite = Image.open(parts / "dpad" / f"{key}.png").convert("RGBA")
        dpad_controls.paste(sprite.getchannel("A"), (int(x - 3), int(y - 3)))

    up = info["dpad"]["up"]
    down = info["dpad"]["down"]
    left = info["dpad"]["left"]
    right = info["dpad"]["right"]
    hub_bounds = (
        left[0] - 3 + Image.open(parts / "dpad" / "left.png").width,
        up[1] - 3 + Image.open(parts / "dpad" / "up.png").height,
        right[0] - 3,
        down[1] - 3,
    )
    hub = Image.new("L", source.size, 0)
    ImageDraw.Draw(hub).rectangle(hub_bounds, fill=255)
    dpad_cluster = ImageChops.lighter(
        dpad_controls.filter(ImageFilter.MaxFilter(9)), hub)
    dpad_cluster = ImageChops.multiply(dpad_cluster, alpha)
    backing_alpha = ImageChops.subtract(dpad_cluster, dpad_controls)
    if dpad_cluster.getbbox() is None:
        raise ValueError("PS5 D-pad cluster mask is empty.")
    backing = source.copy()
    backing.putalpha(backing_alpha)
    backing_path = parts / "dpad" / "backing.png"
    backing_path.parent.mkdir(parents=True, exist_ok=True)
    backing.save(backing_path)
    return dpad_cluster


def build_color_masks(source, model, info, masks_root, parts, sticks):
    alpha = source.getchannel("A")
    primary = Image.new("L", source.size, 0)
    secondary = Image.new("L", source.size, 0)
    draw_primary = ImageDraw.Draw(primary)
    draw_secondary = ImageDraw.Draw(secondary)
    lower_regions = {}
    surround_regions = {}
    dpad_cluster = None

    if model == "ps5":
        draw_primary.polygon(
            [(42, 87), (143, 78), (158, 111), (145, 190), (111, 269),
             (68, 394), (2, 390), (0, 157)], fill=255)
        draw_primary.polygon(
            [(334, 78), (435, 87), (476, 157), (474, 390), (408, 394),
             (365, 269), (331, 190)], fill=255)
        draw_secondary.polygon(
            [(143, 82), (333, 82), (336, 125), (337, 171), (334, 207),
             (327, 232), (316, 253), (302, 268), (286, 279), (190, 279),
             (174, 270), (159, 254), (148, 232), (142, 207), (139, 171),
             (140, 125)], fill=255)
    else:
        pixels = source.load()
        primary_pixels = primary.load()
        secondary_pixels = secondary.load()
        for y in range(source.height):
            for x in range(source.width):
                r, g, b, a = pixels[x, y]
                if a < 24:
                    continue
                maximum = max(r, g, b)
                minimum = min(r, g, b)
                chroma = maximum - minimum
                red = (r == maximum and maximum > 0 and chroma >= maximum * 0.32
                       and abs(g - b) <= chroma * 0.3)
                white = maximum >= 71 and chroma <= maximum * 0.22
                if red:
                    secondary_pixels[x, y] = a
                elif white:
                    primary_pixels[x, y] = a

    if model == "ps5":
        controls = Image.new("L", source.size, 0)
        dpad_cluster = build_dpad_backing(source, info, parts)

        def exclude(path, x, y):
            alpha = Image.open(path).convert("RGBA").getchannel("A")
            controls.paste(alpha, (int(x), int(y)))

        for key, (cx, cy) in info["face"].items():
            sprite = parts / "face" / f"{key}.png"
            image = Image.open(sprite)
            exclude(sprite, cx - image.width // 2, cy - image.height // 2)
        controls = ImageChops.lighter(controls, dpad_cluster)
        for side, (cx, cy) in info["sticks"].items():
            exclude(sticks / "wells" / f"{side}.png", cx - 27, cy - 27)
        for side, (x, y, _, _) in info["triggers"].items():
            exclude(parts / "triggers" / f"{side}.png", x, y)
        for group in ("bumpers", "small"):
            for key, (x, y, _, _) in info[group].items():
                exclude(parts / group / f"{key}.png", x, y)
        x, y, _, _ = info["touchpad"]
        exclude(parts / "touchpad" / "pad.png", x, y)
        cx, cy = info["system"]
        system_path = parts / "system" / "ps.png"
        system = Image.open(system_path)
        exclude(system_path, cx - system.width // 2, cy - system.height // 2)

        primary = ImageChops.subtract(primary, controls)
        secondary = ImageChops.subtract(secondary, controls)
        unassigned = ImageChops.subtract(
            alpha, ImageChops.lighter(primary, secondary))
        lower_windows = {
            "lower_left": (105, 235, 195, 292),
            "lower_right": (source.width - 195, 235, source.width - 105, 292),
        }
        for key, bounds in lower_windows.items():
            window = Image.new("L", source.size, 0)
            ImageDraw.Draw(window).rectangle(bounds, fill=255)
            region = ImageChops.multiply(unassigned, window)
            region = region.filter(ImageFilter.GaussianBlur(0.7))
            region = ImageChops.multiply(region, alpha)
            region = ImageChops.subtract(region, controls)
            lower_regions[key] = region
        for side, (cx, cy) in info["sticks"].items():
            outer = Image.new("L", source.size, 0)
            inner = Image.new("L", source.size, 0)
            ImageDraw.Draw(outer).ellipse((cx - 40, cy - 40, cx + 40, cy + 40), fill=255)
            # Overlap the well edge; the well alpha is subtracted below to prevent tint bleed.
            ImageDraw.Draw(inner).ellipse((cx - 25, cy - 25, cx + 25, cy + 25), fill=255)
            annulus = ImageChops.subtract(outer, inner)
            region = ImageChops.multiply(unassigned, annulus)
            region = ImageChops.multiply(region, alpha)
            surround_regions[side] = ImageChops.subtract(region, controls)
    primary = primary.filter(ImageFilter.GaussianBlur(0.7))
    secondary = secondary.filter(ImageFilter.GaussianBlur(0.7))
    if dpad_cluster is not None:
        primary = ImageChops.subtract(primary, dpad_cluster)
        secondary = ImageChops.subtract(secondary, dpad_cluster)
    primary = ImageChops.subtract(primary, secondary)
    primary = ImageChops.multiply(primary, alpha)
    secondary = ImageChops.multiply(secondary, alpha)
    body_masks = masks_root / "body" if model == "ps5" else masks_root
    body_masks.mkdir(parents=True, exist_ok=True)
    primary_layer = Image.new("RGBA", source.size, (255, 255, 255, 0))
    primary_layer.putalpha(primary)
    primary_layer.save(body_masks / "primary.png")
    secondary_layer = Image.new("RGBA", source.size, (255, 255, 255, 0))
    secondary_layer.putalpha(secondary)
    secondary_layer.save(body_masks / "secondary.png")
    if model == "ps5":
        part_masks = masks_root / "parts"
        part_masks.mkdir(parents=True, exist_ok=True)
        for key, part_path in (
            ("l1", parts / "bumpers" / "l.png"),
            ("r1", parts / "bumpers" / "r.png"),
            ("ps", parts / "system" / "ps.png"),
            ("touchpad", parts / "touchpad" / "pad.png"),
        ):
            sprite = Image.open(part_path).convert("RGBA")
            layer = Image.new("RGBA", sprite.size, (255, 255, 255, 0))
            layer.putalpha(sprite.getchannel("A"))
            layer.save(part_masks / f"{key}.png")
        for key, region in lower_regions.items():
            layer = Image.new("RGBA", source.size, (255, 255, 255, 0))
            layer.putalpha(region)
            layer.save(part_masks / f"{key}.png")
        for side, region in surround_regions.items():
            layer = Image.new("RGBA", source.size, (255, 255, 255, 0))
            layer.putalpha(region)
            layer.save(part_masks / f"stick_surround_{side}.png")
    if primary.getbbox() is None or secondary.getbbox() is None:
        raise ValueError(f"{model}: expected non-empty primary and secondary color masks")


def clear_stick_caps(source, info):
    if info["model"] == "ps5" and info["name"] == "original":
        return source.copy()
    cleaned = source.copy()
    pixels = cleaned.load()
    radius = round(min(source.size) * 0.043)
    for cx, cy in info["sticks"].values():
        ring = []
        for degree in range(360):
            angle = degree * math.pi / 180
            x = round(cx + (radius + 2) * math.cos(angle))
            y = round(cy + (radius + 2) * math.sin(angle))
            if 0 <= x < source.width and 0 <= y < source.height:
                ring.append(source.getpixel((x, y)))
        if not ring:
            continue
        shade = tuple(sum(pixel[channel] for pixel in ring) // len(ring) for channel in range(3))
        for y in range(max(0, cy - radius), min(source.height, cy + radius + 1)):
            for x in range(max(0, cx - radius), min(source.width, cx + radius + 1)):
                distance = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
                if distance > radius:
                    continue
                fade = 0.72 + 0.28 * distance / radius
                old = pixels[x, y]
                pixels[x, y] = tuple(int(shade[i] * fade) for i in range(3)) + (old[3],)
    return cleaned


def restore_ps5_grip_silhouette(source):
    alpha = source.getchannel("A")
    for y in range(320, source.height):
        row = alpha.crop((0, y, source.width, y + 1))
        peak = row.getextrema()[1]
        if peak == 0:
            continue
        scale = 255 / max(16, peak)
        row = row.point(lambda value, factor=scale: min(255, round(value * factor)))
        alpha.paste(row, (0, y))
    restored = source.copy()
    restored.putalpha(alpha)
    return restored


def mask_stick_cap(path, destination):
    sprite = Image.open(path).convert("RGBA")
    mask = Image.new("L", sprite.size, 0)
    radius = round(min(sprite.size) * 0.38)
    ImageDraw.Draw(mask).ellipse(
        (sprite.width // 2 - radius, sprite.height // 2 - radius,
         sprite.width // 2 + radius, sprite.height // 2 + radius),
        fill=255,
    )
    mask = mask.filter(ImageFilter.GaussianBlur(0.45))
    sprite.putalpha(ImageChops.multiply(sprite.getchannel("A"), mask))
    destination.parent.mkdir(parents=True, exist_ok=True)
    sprite.save(destination)


def align_trigger_artwork(source, info, offset):
    aligned = source.copy()
    if offset <= 0:
        return aligned
    for x, target_y, width, height in info["triggers"].values():
        original_y = target_y - offset
        trigger = source.crop((x, original_y, x + width, original_y + height))
        aligned.paste((0, 0, 0, 0), (x, original_y, x + width, original_y + height))
        aligned.alpha_composite(trigger, (x, target_y))
    return aligned


def write_slots(directory, model, info):
    if model == "ps5":
        document = {
            "model": model,
            "design": info["name"] if info["custom"] else "standard",
            "size": list(info["size"]),
            "base": "base/body.png",
            "color_masks": ({
                "body": {"primary": "masks/body/primary.png",
                         "secondary": "masks/body/secondary.png"},
                "parts": {key: f"masks/parts/{key}.png" for key in
                          ("l1", "r1", "lower_left", "lower_right", "ps", "touchpad",
                           "stick_surround_l", "stick_surround_r")},
            } if info["name"] == "original" else {}),
            "parts": {
                "dpad": {key: f"parts/dpad/{key}.png" for key in info["dpad"]} | {
                    "backing": "parts/dpad/backing.png"},
                "face": {key: f"parts/face/{key}.png" for key in info["face"]},
                "bumpers": {"l1": "parts/bumpers/l.png", "r1": "parts/bumpers/r.png"},
                "triggers": {"l2": "parts/triggers/l.png", "r2": "parts/triggers/r.png"},
                "small": {key: f"parts/small/{key}.png" for key in info["small"]},
                "system": {"ps": "parts/system/ps.png"},
                "touchpad": {"pad": "parts/touchpad/pad.png"},
                "sticks": {
                    "wells": {side: f"sticks/wells/{side}.png" for side in info["sticks"]},
                    "caps": {side: f"sticks/caps/{side}.png" for side in info["sticks"]},
                },
            },
            "pressed": {
                "dpad": "pressed/dpad/",
                "face": "pressed/face/",
                "bumpers": "pressed/bumpers/",
                "triggers": "pressed/triggers/",
                "small": "pressed/small/",
                "system": "pressed/system/ps.png",
                "touchpad": "pressed/touchpad/pad.png",
                "sticks": {side: f"pressed/sticks/{side}3.png" for side in ("l", "r")},
            },
            "slots": {
                "face": info["face"], "dpad": info["dpad"],
                "sticks": info["sticks"], "triggers": info["triggers"],
                "bumpers": info["bumpers"], "touchpad": info["touchpad"],
                "small": info["small"], "system": info["system"],
            },
        }
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "slots.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
        return
    document = {
        "model": model,
        "design": info["name"] if info["custom"] else "standard",
        "size": list(info["size"]),
        "fixed_parts": {
            "left_stick_well": "parts/wells/l.png",
            "right_stick_well": "parts/wells/r.png",
            "triggers": "parts/triggers/",
        },
        "moving": {
            "left_stick": "parts/sticks/l.png",
            "right_stick": "parts/sticks/r.png",
        },
        "pressed_overlays": "overlays/",
        "slots": {
            "face": info["face"],
            "dpad": info["dpad"],
            "sticks": info["sticks"],
            "triggers": info["triggers"],
            "bumpers": info["bumpers"],
            "touchpad": info["touchpad"],
            "small": info["small"],
            "system": info["system"],
        },
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "slots.json").write_text(json.dumps(document, indent=2), encoding="utf-8")


def generated_paths(info):
    if info["model"] == "ps5":
        root = (overlay.PS5_ASSET_DIR if info["name"] == "original"
                else info["directory"])
        return {
            "root": root,
            "base": root / "base" / "body.png",
            "parts": root / "parts",
            "sticks": root / "sticks",
            "pressed": root / "pressed",
            "masks": root / "masks",
            "slots": root,
            "ps5": True,
        }
    if info["custom"]:
        root = info["directory"]
        return {
            "root": root,
            "base": root / "layers" / "base.png",
            "parts": root / "parts",
            "sticks": root / "parts",
            "pressed": root / "overlays",
            "masks": overlay.MODEL_LAYER_DIR[info["model"]] / "masks",
            "slots": root / "layers",
            "ps5": False,
        }
    root = overlay.MODEL_LAYER_DIR[info["model"]]
    return {
        "root": root,
        "base": root / "base.png",
        "parts": root / "parts",
        "sticks": root / "parts",
        "pressed": root / "overlays",
        "masks": root / "masks",
        "slots": root,
        "ps5": False,
    }


def save_sprite(source, destination, bounds, shape):
    x, y, width, height = bounds
    bounds = (
        max(0, int(x)),
        max(0, int(y)),
        min(source.width, int(x + width)),
        min(source.height, int(y + height)),
    )
    sprite = source.crop(bounds).convert("RGBA")
    if shape == "source":
        mask = sprite.getchannel("A")
    else:
        mask = Image.new("L", sprite.size, 0)
        draw = ImageDraw.Draw(mask)
        if shape == "circle":
            draw.ellipse((1, 1, sprite.width - 2, sprite.height - 2), fill=255)
        else:
            draw.rounded_rectangle(
                (1, 1, sprite.width - 2, sprite.height - 2),
                radius=max(3, min(sprite.size) // 5),
                fill=255,
            )
        mask = ImageChops.multiply(sprite.getchannel("A"), mask.filter(ImageFilter.GaussianBlur(0.55)))
    sprite.putalpha(mask)
    destination.parent.mkdir(parents=True, exist_ok=True)
    sprite.save(destination)


def save_pressed_overlays(parts, root, sticks, ps5_layout=False):

    def copy_mask(source, destination):
        image = Image.open(source).convert("RGBA")
        layer = Image.new("RGBA", image.size, (255, 255, 255, 0))
        layer.putalpha(image.getchannel("A"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        layer.save(destination)

    groups = (("face", "dpad", "triggers", "bumpers", "small") if ps5_layout
              else ("face", "dpad", "triggers", "buttons"))
    for group in groups:
        source_dir = parts / group
        if not source_dir.exists():
            continue
        target_group = group
        for source in source_dir.glob("*.png"):
            if group == "dpad" and source.stem == "backing":
                continue
            if group == "buttons" and source.stem in ("create", "options"):
                target_group = "small"
            elif group == "buttons":
                target_group = "bumpers"
            destination = root / target_group / source.name
            if group == "triggers":
                image = Image.open(source).convert("RGBA")
                alpha = image.getchannel("A")
                luminance = ImageOps.grayscale(image)
                label_region = Image.new("L", image.size, 0)
                label_draw = ImageDraw.Draw(label_region)
                label_draw.rectangle(
                    (image.width * 0.25, image.height * 0.3,
                     image.width * 0.75, image.height * 0.72), fill=255)
                dark_label = ImageChops.multiply(
                    label_region, luminance.point(lambda value: 255 if value < 32 else 0))
                alpha = ImageChops.subtract(alpha, dark_label)
                image.putalpha(alpha)
                destination.parent.mkdir(parents=True, exist_ok=True)
                image.save(destination)
            else:
                copy_mask(source, destination)
    for side in ("l", "r"):
        cap = sticks / "caps" / f"{side}.png" if ps5_layout else sticks / "sticks" / f"{side}.png"
        copy_mask(cap, root / "sticks" / f"{side}3.png")
    if ps5_layout:
        copy_mask(parts / "touchpad" / "pad.png", root / "touchpad" / "pad.png")
        copy_mask(parts / "system" / "ps.png", root / "system" / "ps.png")
    else:
        copy_mask(parts / "touchpad.png", root / "touchpad.png")
        copy_mask(parts / "system.png", root / "system.png")


def main(model_filter=None):
    total = 0
    selected_assets = {}
    selected_models = ({model_filter} if model_filter else set(overlay.MODEL_BASE_SKINS))
    for model, skin_name in overlay.MODEL_BASE_SKINS.items():
        if model not in selected_models:
            continue
        info = overlay.SKINS[skin_name]
        shell_path = info["file"]
        shell = Image.open(shell_path).convert("RGBA")
        if shell.size != info["size"]:
            raise ValueError(f"{skin_name}: expected {info['size']}, got {shell.size}")

        paths = generated_paths(info)
        base = clear_stick_caps(shell, info)
        if skin_name == "ps5-original":
            base = restore_ps5_grip_silhouette(base)
        base = align_trigger_artwork(base, info, TRIGGER_ARTWORK_OFFSETS.get(skin_name, 0))
        paths["base"].parent.mkdir(parents=True, exist_ok=True)
        base.save(paths["base"])
        selected_assets[skin_name] = (info, base, paths)
        write_slots(paths["slots"], model, info)

    selected_names = {
        name for model, name in overlay.MODEL_BASE_SKINS.items()
        if model in selected_models
    } | {
        key for key, info in overlay.SKINS.items()
        if info["model"] in selected_models
        and (info["custom"] or
             (info["model"] == "ps5" and info["name"] != "original"))
    }
    for name in selected_names:
        info = overlay.SKINS[name]
        shell_path = info["file"]
        shell = Image.open(shell_path).convert("RGBA")
        if shell.size != info["size"]:
            raise ValueError(f"{name}: expected {info['size']}, got {shell.size}")
        paths = (selected_assets[name][2] if name in selected_assets
                 else generated_paths(info))
        parts = paths["parts"]
        sticks = paths["sticks"]
        if name not in selected_assets:
            asset_source = clear_stick_caps(shell, info)
            paths["base"].parent.mkdir(parents=True, exist_ok=True)
            asset_source.save(paths["base"])
            write_slots(paths["slots"], info["model"], info)
        else:
            asset_source = selected_assets[name][1]

        for side, (cx, cy) in info["sticks"].items():
            well_radius = 27 if name == "ps5-original" else 34
            well_path = (sticks / "wells" / f"{side}.png" if paths["ps5"]
                         else parts / "wells" / f"{side}.png")
            save_sprite(
                asset_source,
                well_path,
                (cx - well_radius, cy - well_radius, well_radius * 2, well_radius * 2),
                "circle",
            )

        for key, (cx, cy) in info["face"].items():
            radius = 19
            save_sprite(shell, parts / "face" / f"{key}.png",
                        (cx - radius, cy - radius, radius * 2, radius * 2), "circle")
            total += 1

        for key, bounds in info["dpad"].items():
            x, y, width, height = bounds
            save_sprite(shell, parts / "dpad" / f"{key}.png",
                        (x - 3, y - 3, width + 6, height + 6), "rounded")
            total += 1

        for side, (cx, cy) in info["sticks"].items():
            radius = 27 if name == "ps5-original" else 34
            original_cap = info["directory"] / "parts" / "sticks" / f"{side}.png"
            cap_path = (sticks / "caps" / f"{side}.png" if paths["ps5"]
                        else parts / "sticks" / f"{side}.png")
            if paths["ps5"] and original_cap.exists():
                mask_stick_cap(original_cap, cap_path)
            else:
                save_sprite(shell, cap_path,
                            (cx - radius, cy - radius, radius * 2, radius * 2), "circle")
                mask_stick_cap(cap_path, cap_path)
            total += 1

        for kind in ("triggers", "bumpers", "small"):
            for key, bounds in info[kind].items():
                source_group = "triggers" if kind == "triggers" else "buttons"
                target_group = kind if paths["ps5"] else source_group
                original_asset = info["directory"] / "parts" / source_group / f"{key}.png"
                destination = parts / target_group / f"{key}.png"
                if kind == "triggers":
                    save_sprite(asset_source, destination, bounds, "source")
                elif name == "ps5-original" and original_asset.exists():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(original_asset, destination)
                else:
                    shape = "source" if kind == "triggers" else "rounded"
                    save_sprite(asset_source, destination, bounds, shape)
                total += 1

        touchpad_path = (parts / "touchpad" / "pad.png" if paths["ps5"]
                         else parts / "touchpad.png")
        save_sprite(shell, touchpad_path, info["touchpad"], "rounded")
        cx, cy = info["system"]
        radius = 16
        system_path = (parts / "system" / "ps.png" if paths["ps5"]
                       else parts / "system.png")
        save_sprite(shell, system_path,
                    (cx - radius, cy - radius, radius * 2, radius * 2), "circle")
        total += 2
        if paths["ps5"] and name != "ps5-original":
            build_dpad_backing(asset_source, info, parts)
        save_pressed_overlays(parts, paths["pressed"], sticks, paths["ps5"])
        if name == overlay.MODEL_BASE_SKINS[info["model"]]:
            build_color_masks(
                asset_source, info["model"], info,
                paths["masks"], parts, sticks)
        print(f"Built input sprites for {name}.")
    print(f"Built {total} transparent input sprites.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build controller layers and input sprites.")
    parser.add_argument("--model", choices=sorted(overlay.MODEL_BASE_SKINS),
                        help="Build one controller model only.")
    main(parser.parse_args().model)
