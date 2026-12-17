"""Generate the locally bundled scanner icon."""

from pathlib import Path

from PIL import Image, ImageDraw


def main() -> None:
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((38, 130, 218, 210), radius=10, fill="#aaaaaa", outline="#202020", width=6)
    draw.polygon([(49, 132), (78, 105), (203, 105), (217, 132)], fill="#dddddd", outline="#202020", width=6)
    draw.rectangle((82, 25, 180, 119), fill="white", outline="#202020", width=6)
    for y, width in ((49, 64), (66, 54), (83, 64)):
        draw.rectangle((99, y, 99 + width, y + 5), fill="#303030")
    draw.line((55, 151, 201, 151), fill="#303030", width=5)
    draw.ellipse((177, 175, 190, 188), fill="#317b31", outline="#202020", width=2)
    image.save(Path(__file__).with_name("scanner.ico"), sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])


if __name__ == "__main__":
    main()
