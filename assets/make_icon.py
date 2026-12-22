# -*- coding: utf-8 -*-
"""把 icon_raw.png 处理成多尺寸 .ico"""
from PIL import Image

src = Image.open("icon_raw.png").convert("RGBA")
w, h = src.size
px = src.load()

# 把接近白色的背景像素变透明
for y in range(h):
    for x in range(w):
        r, g, b, a = px[x, y]
        if r > 240 and g > 240 and b > 240:
            px[x, y] = (r, g, b, 0)

# 裁到非透明内容的边界
bbox = src.getbbox()
icon = src.crop(bbox)
# 再补一点边距让它舒服一点
pad = 40
side = max(icon.size) + pad * 2
canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
canvas.paste(icon, ((side - icon.size[0]) // 2, (side - icon.size[1]) // 2), icon)

# 保存 PNG（预览用）
canvas.save("icon.png")

# 多尺寸 ICO
sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
canvas.save("icon.ico", format="ICO", sizes=sizes)
print("ico saved")
