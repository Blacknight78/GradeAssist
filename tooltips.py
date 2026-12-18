"""Delayed mouse help for the Grade Assist canvas."""
import math


class CanvasTooltips:
    def __init__(self, canvas, pixels, enabled=True):
        self.canvas = canvas
        self.pixels = pixels
        self.enabled = enabled
        self.items = {}
        self.pointer = None
        self.anchor = None
        self.message = None
        self.timer = None
        self.visible = False

    def add(self, item, message):
        if message:
            self.items[item] = message
        return item

    def motion(self, x, y):
        if self.anchor is not None and math.dist(self.anchor,(x,y))>self.pixels(7):
            self.clear()
        self.pointer = x, y
        self.refresh()

    def clear(self, _event=None):
        self.pointer = None
        self.refresh()

    def refresh(self):
        message = None
        if self.enabled and self.pointer is not None:
            x, y = self.pointer
            items = self.canvas.find_overlapping(x-2, y-2, x+2, y+2)
            message = next((self.items[i] for i in reversed(items) if i in self.items), None)
        if message != self.message:
            if self.timer is not None:
                self.canvas.after_cancel(self.timer)
                self.timer = None
            self.canvas.delete("tooltip")
            self.visible = False
            self.message = message
            self.anchor = self.pointer if message else None
            if message:
                self.timer = self.canvas.after(650, self.show)
        elif self.visible and not self.canvas.find_withtag("tooltip"):
            self.show()

    def show(self):
        self.timer = None
        if not self.message or self.pointer is None:
            return
        c, px = self.canvas, self.pixels
        x, y = self.pointer
        width, height = int(c["width"]), int(c["height"])
        margin = px(7)
        item = c.create_text(0,0,text=self.message,anchor="nw",fill="#ffffff",
                             font=("Segoe UI", -px(13)),
                             width=min(px(275),width-4*margin),tags=("tooltip",))
        left, top, right, bottom = c.bbox(item)
        box_width, box_height = right-left+2*margin, bottom-top+2*margin
        box_x = max(margin,min(x+margin,width-box_width-margin))
        box_y = y+px(20)
        if box_y+box_height>height-margin:
            box_y = max(margin,y-box_height-px(12))
        if box_height+2*margin>height:
            c.delete(item)
            return
        c.move(item,box_x+margin-left,box_y+margin-top)
        box = c.create_rectangle(box_x,box_y,box_x+box_width,box_y+box_height,
                                 fill="#243947",outline="#7893a3",tags=("tooltip",))
        c.tag_lower(box,item)
        self.visible = True
