"""The first-run walkthrough: a card that points at one part of the window at a time.

It never blocks the program, so each step can be tried while it is showing.
"""
import tkinter as tk

STEPS = (
    (None, None, 'Welcome to GlyphPDF',
     'This takes about a minute. You can try each step as it is shown, and leave at any time.\n\n'
     'Find it again under Help > Walkthrough.'),
    ('Map', 'Open PDF', 'Open your map',
     'Open a georeferenced PDF now, or drop one on the window, so you can try the next steps on it.\n\n'
     'Some lists ask for one thing first, such as a block, site or project name.'),
    ('Edit', 'palette', 'Pick what to draw',
     'Click a feature in this list, then draw it on the map. The checkbox beside it only shows or hides it.'),
    ('Edit', 'canvas', 'Draw it',
     'Point: one click.\nLine or area: click each corner, then double-click to finish.\n'
     'Direction or slope arrow: drag a short line the way it points.\n\nScroll to zoom. Ctrl+Z undoes.'),
    ('Edit', 'attr_pane', 'Fill in the details',
     'Whatever you just drew shows here. Type its name, number or notes, now or later.'),
    ('Map', 'Distance', 'Measure',
     'Distance and Area show sizes as you click. Save keeps the measurement on the map.'),
    ('Map', 'This Map Only', 'Other people\'s markups',
     'Markups from other maps show up where they overlap. This button hides them and brings them back.'),
    ('Share', 'Share Export', 'Send your work',
     'Share Export makes one ZIP for the office. Save PDF makes a copy of the map with your markups in it.\n\n'
     'Both point out anything unfinished first. Your work itself saves on its own.'),
    (None, 'switch', 'Everyday PDFs',
     'Document is for everything else: comments, forms, editing, comparing. PDFs open on the side that suits them, '
     'and this switches by hand.'),
)


class Tour:
    def __init__(self, app, colours, semi, font, button, done):
        self.app, self.c, self.semi, self.font, self.button, self.done = app, colours, semi, font, button, done
        self.at, self.before, self.seen, self.job = 0, app.tab, None, None
        self.edges = [tk.Frame(app.root, bg=colours['mark']) for _ in range(4)]
        self.card = None
        self.show()
        self.watch()

    def target(self, name):
        w = (self.app.ribbon.get(name) or getattr(self.app, name, None)) if name else None
        return w if w is not None and w.winfo_ismapped() else None

    def show(self):
        """Write the card for the step. It then stays as it is, so nothing moves away under the mouse."""
        if self.card:
            self.card.destroy()
        tab, _, title, text = STEPS[self.at]
        if tab and self.app.view == 'map':
            self.app.show_tab(tab)
        self.card = card = tk.Frame(self.app.root, bg='#ffffff', highlightthickness=1, highlightbackground=self.c['accent'], padx=18, pady=14)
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
        self.seen = None
        self.place()

    def watch(self):
        """Follow the window and what is pointed at, and move only when one of them has."""
        self.place()
        self.job = self.app.root.after(200, self.watch)

    def place(self):
        root = self.app.root
        root.update_idletasks()
        W, H = root.winfo_width(), root.winfo_height()
        w, box = self.target(STEPS[self.at][1]), None
        if w is not None:
            box = (w.winfo_rootx() - root.winfo_rootx(), w.winfo_rooty() - root.winfo_rooty(), w.winfo_width(), w.winfo_height())
        now = W, H, box, self.app.view
        if now == self.seen:
            return
        self.seen = now
        if self.app.view != 'map':              # a document is being looked at: wait until the map is back
            for p in self.edges + [self.card]:
                p.place_forget()
            return
        if box:
            (x, y, bw, bh), t = box, 3
            for edge, (ex, ey, ew, eh) in zip(self.edges, ((x, y, bw, t), (x, y + bh - t, bw, t), (x, y, t, bh), (x + bw - t, y, t, bh))):
                edge.place(x=ex, y=ey, width=ew, height=eh)
                edge.lift()
        else:
            for edge in self.edges:
                edge.place_forget()
        cw, ch = self.card.winfo_reqwidth(), self.card.winfo_reqheight()
        x, y = (W - cw) // 2, (H - ch) // 2
        if box:
            bx, by, bw, bh = box
            if bw > W * 0.4:                                    # the map itself: sit in its upper corner
                x, y = bx + 24, by + 24
            elif bh > H * 0.4:                                  # a side pane: sit beside it
                x, y = (bx + bw + 14 if bx < W / 2 else bx - cw - 14), by + 60
            else:                                               # a button: sit under it
                x, y = bx, by + bh + 12
        elif STEPS[self.at][1]:                                 # its tab is not showing just now: out of the way
            x, y = W - cw - 24, H - ch - 50
        self.card.place(x=max(8, min(x, W - cw - 8)), y=max(8, min(y, H - ch - 8)))
        self.card.lift()

    def go(self, step):
        self.at = max(0, min(len(STEPS) - 1, self.at + step))
        self.show()

    def finish(self):
        self.app.root.after_cancel(self.job)
        for p in self.edges + [self.card]:
            p.destroy()
        if self.before and self.app.view == 'map':
            self.app.show_tab(self.before)
        self.done()
