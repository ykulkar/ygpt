from PIL import Image, ImageDraw
for s in (192, 512):
    im = Image.new("RGB", (s, s), "#c0392b"); d = ImageDraw.Draw(im)
    d.ellipse([s*.14, s*.14, s*.86, s*.86], fill="#faf7f2")          # bowl / plate
    d.ellipse([s*.36, s*.36, s*.64, s*.64], fill="#c0392b")          # hinomaru-style centre
    d.line([s*.62, s*.18, s*.86, s*.62], fill="#3b2a1a", width=max(4, s//28))  # chopsticks
    d.line([s*.70, s*.14, s*.92, s*.56], fill="#3b2a1a", width=max(4, s//28))
    im.save(f"/app/static/icon-{s}.png")
