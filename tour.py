"""The first-run walkthrough: a card that points at one part of the window at a time.

It never blocks the program, so each step can be tried while it is showing.
"""
import tkinter as tk

STEPS = (
    (None, None, 'Welcome to GlyphPDF',
     'This takes about a minute. You can try each step as it is shown, and leave at any time.\n\n'
     'Find it again under Help > Walkthrough.'),
    ('Map', 'Open PDF', 'Open your map',
     'Start with the PDF you were sent. For a logging plan, GlyphPDF asks for one thing: the block name.'),
    ('Edit', 'palette', 'Pick what to draw',
     'Click a feature in this list, then draw it on the map. The checkbox beside it only shows or hides it.'),
    ('Edit', 'canvas', 'Draw it',
     'Point: one click.\nLine or area: click each corner, then double-click to finish.\n'
     'Slope arrow: drag a short line pointing downhill.\n\nScroll to zoom. Ctrl+Z undoes.'),
    ('Edit', 'attr_pane', 'Fill in the details',
     'Whatever you just drew shows here. Type the slope percent, corner number or name, now or later. '
     'For a slope arrow, lidar can suggest the percent.'),
    ('Map', 'This Map Only', 'Other people\'s markups',
     'Markups from other maps show up where they overlap. This button hides them and brings them back.'),
    ('Share', 'Share Export', 'Send your work',
     'Share Export makes one ZIP for the office. Save PDF makes a copy of the map with your markups in it.\n\n'
     'Both point out anything unfinished first. Your work itself saves on its own.'),
)


class Tour:
    def __init__(self, app, colours, semi, font, button, done):
        self.app, self.c, self.semi, self.font, self.button, self.done = app, colours, semi, font, button, done
        self.at, self.parts, self.before = 0, [], app.tab
        self.bind = app.root.bind('<Configure>', lambda e: self.later(), add='+')
        self.job = None
        self.show()

    def later(self):
        if self.job is None and self.parts:
            self.job = self.app.root.after(150, self.show)

    def target(self, name):
        if name is None:
            return None
        return self.app.ribbon.get(name) or getattr(self.app, name, None)

    def clear(self):
        for w in self.parts:
            w.destroy()
        self.parts = []

    def show(self):
        if self.job is not None:
            self.app.root.after_cancel(self.job)
            self.job = None
        self.clear()
        root = self.app.root
        tab, name, title, text = STEPS[self.at]
        if tab:
            self.app.show_tab(tab)
        root.update_idletasks()
        W, H = root.winfo_width(), root.winfo_height()
        w = self.target(name)
        box = None
        if w is not None and w.winfo_ismapped():
            x, y = w.winfo_rootx() - root.winfo_rootx(), w.winfo_rooty() - root.winfo_rooty()
            box = (x, y, w.winfo_width(), w.winfo_height())
            t = 3
            for bx, by, bw, bh in ((x, y, box[2], t), (x, y + box[3] - t, box[2], t), (x, y, t, box[3]), (x + box[2] - t, y, t, box[3])):
                edge = tk.Frame(root, bg=self.c['mark'])
                edge.place(x=bx, y=by, width=bw, height=bh)
                self.parts.append(edge)
        card = tk.Frame(root, bg='#ffffff', highlightthickness=1, highlightbackground=self.c['accent'], padx=18, pady=14)
        self.parts.append(card)
        tk.Label(card, text=title, bg='#ffffff', fg=self.c['text'], font=self.semi(13), anchor='w').pack(fill='x')
        tk.Label(card, text=text, bg='#ffffff', fg='#3b424a', font=(self.font, 10), justify='left', anchor='w',
                 wraplength=320).pack(fill='x', pady=(6, 12))
        row = tk.Frame(card, bg='#ffffff')
        row.pack(fill='x')
        last = self.at == len(STEPS) - 1
        tk.Label(row, text='%d of %d' % (self.at + 1, len(STEPS)), bg='#ffffff', fg=self.c['muted'],
                 font=(self.font, 9)).pack(side='left', padx=(0, 30))
        self.button(row, 'Done' if last else 'Next', self.finish if last else lambda: self.go(1), True).pack(side='right')
        if self.at:
            self.button(row, 'Back', lambda: self.go(-1)).pack(side='right', padx=6)
        if not last:
            self.button(row, 'Skip', self.finish).pack(side='right', padx=(0, 0 if self.at else 6))
        card.update_idletasks()
        cw, ch = card.winfo_reqwidth(), card.winfo_reqheight()
        x, y = (W - cw) // 2, (H - ch) // 2
        if box:
            bx, by, bw, bh = box
            if bw > W * 0.4:                                    # the map itself: sit in its upper corner
                x, y = bx + 24, by + 24
            elif bh > H * 0.4:                                  # a side pane: sit beside it
                x, y = (bx + bw + 14 if bx < W / 2 else bx - cw - 14), by + 60
            else:                                               # a button: sit under it
                x, y = bx, by + bh + 12
        card.place(x=max(8, min(x, W - cw - 8)), y=max(8, min(y, H - ch - 8)))
        for p in self.parts:
            p.lift()

    def go(self, step):
        self.at = max(0, min(len(STEPS) - 1, self.at + step))
        self.show()

    def finish(self):
        if self.job is not None:
            self.app.root.after_cancel(self.job)
        self.clear()
        self.app.root.unbind('<Configure>', self.bind)
        if self.before:
            self.app.show_tab(self.before)
        self.done()
