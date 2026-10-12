"""Render the app's simple vector design into Windows icon sizes."""
from pathlib import Path
from PIL import Image, ImageDraw


def generate():
    scale = 4
    image = Image.new('RGBA', (256 * scale, 256 * scale))
    draw = ImageDraw.Draw(image)

    def rectangle(box, radius, color):
        draw.rounded_rectangle(tuple(value * scale for value in box),
                               radius=radius * scale, fill=color)

    rectangle((8, 8, 248, 248), 52, '#111827')
    rectangle((36, 44, 178, 156), 18, '#0ea5e9')
    rectangle((48, 70, 166, 144), 6, '#153a54')
    rectangle((78, 100, 220, 212), 18, '#10b981')
    rectangle((90, 126, 208, 200), 6, '#123d37')
    for x, y in ((52, 57), (65, 57), (94, 113), (107, 113)):
        draw.ellipse(((x-4)*scale, (y-4)*scale, (x+4)*scale, (y+4)*scale), fill='white')
    for points in (
        ((103, 139), (168, 139), (168, 127), (189, 147), (168, 167), (168, 155), (103, 155)),
        ((153, 174), (88, 174), (88, 162), (67, 182), (88, 202), (88, 190), (153, 190)),
    ):
        draw.polygon([(x*scale, y*scale) for x, y in points], fill='white')
    image = image.resize((256, 256), Image.Resampling.LANCZOS)
    assets = Path(__file__).resolve().parent.parent / 'assets'
    assets.mkdir(exist_ok=True)
    image.save(assets / 'app.png')
    image.save(assets / 'app.ico', sizes=[(size, size) for size in (16, 20, 24, 32, 40, 48, 64, 128, 256)])


if __name__ == '__main__':
    generate()
