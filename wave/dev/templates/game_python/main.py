"""{{name}} - a small Python game made with WAVE.

tkinter comes with Python on Windows and macOS. On Linux install it with:
    sudo apt install python3-tk

Run it:
    python main.py
"""

import random
import tkinter as tk

WIDTH = 480
HEIGHT = 320
SPEED = 8
ROUND_SECONDS = 20


class Game:
    def __init__(self, root):
        self.root = root
        self.root.title("{{name}}")
        self.root.resizable(False, False)

        self.canvas = tk.Canvas(root, width=WIDTH, height=HEIGHT, bg="#111a26",
                                highlightthickness=0)
        self.canvas.pack()

        bar = tk.Frame(root, bg="#0d1117")
        bar.pack(fill="x")
        self.score_label = tk.Label(bar, text="Score: 0", fg="#e6edf3",
                                    bg="#0d1117", font=("Segoe UI", 11))
        self.score_label.pack(side="left", padx=10, pady=6)
        tk.Button(bar, text="Restart", command=self.reset).pack(side="right",
                                                                padx=10, pady=4)

        self.keys = set()
        self.root.bind("<KeyPress>", self.on_press)
        self.root.bind("<KeyRelease>", self.on_release)
        self.root.bind("<Left>", lambda _e: self.move(-SPEED, 0))
        self.root.bind("<Right>", lambda _e: self.move(SPEED, 0))
        self.root.bind("<Up>", lambda _e: self.move(0, -SPEED))
        self.root.bind("<Down>", lambda _e: self.move(0, SPEED))

        self.reset()

    def reset(self):
        self.score = 0
        self.time_left = ROUND_SECONDS
        self.over = False
        self.px = 40
        self.py = 40
        self.coin = [200, 120]
        self.score_label.config(text="Score: 0")
        self.draw()
        self.tick()

    def on_press(self, event):
        self.keys.add(event.keysym.lower())

    def on_release(self, event):
        self.keys.discard(event.keysym.lower())

    def move(self, dx, dy):
        if self.over:
            return
        self.px = max(0, min(WIDTH - 22, self.px + dx))
        self.py = max(0, min(HEIGHT - 22, self.py + dy))
        self.check_coin()

    def place_coin(self):
        self.coin = [random.randint(20, WIDTH - 40), random.randint(20, HEIGHT - 40)]

    def check_coin(self):
        if abs(self.px + 11 - (self.coin[0] + 7)) < 16 and \
                abs(self.py + 11 - (self.coin[1] + 7)) < 16:
            self.score += 1
            self.score_label.config(text="Score: {0}".format(self.score))
            self.place_coin()
            self.time_left = min(30, self.time_left + 2)

    def tick(self):
        if self.over:
            return
        if "a" in self.keys or "left" in self.keys:
            self.px = max(0, self.px - SPEED)
        if "d" in self.keys or "right" in self.keys:
            self.px = min(WIDTH - 22, self.px + SPEED)
        if "w" in self.keys or "up" in self.keys:
            self.py = max(0, self.py - SPEED)
        if "s" in self.keys or "down" in self.keys:
            self.py = min(HEIGHT - 22, self.py + SPEED)
        self.check_coin()

        self.time_left -= 0.1
        if self.time_left <= 0:
            self.time_left = 0
            self.over = True

        self.draw()
        self.root.after(100, self.tick)

    def draw(self):
        self.canvas.delete("all")
        self.canvas.create_oval(self.coin[0], self.coin[1],
                                self.coin[0] + 14, self.coin[1] + 14,
                                fill="#f2cc60", outline="")
        self.canvas.create_rectangle(self.px, self.py, self.px + 22, self.py + 22,
                                     fill="#2f81f7", outline="")
        self.canvas.create_text(12, HEIGHT - 14, anchor="w", fill="#8b98a5",
                                text="Time: {0}s".format(int(self.time_left + 0.99)),
                                font=("Segoe UI", 10))
        if self.over:
            self.canvas.create_rectangle(0, 0, WIDTH, HEIGHT, fill="#0d1117",
                                         stipple="gray50", outline="")
            self.canvas.create_text(WIDTH / 2, HEIGHT / 2 - 10, fill="#e6edf3",
                                    text="Game over", font=("Segoe UI", 18))
            self.canvas.create_text(WIDTH / 2, HEIGHT / 2 + 18, fill="#e6edf3",
                                    text="Score: {0} - Restart dabao".format(self.score),
                                    font=("Segoe UI", 11))


def main():
    root = tk.Tk()
    root.configure(bg="#0d1117")
    Game(root)
    root.mainloop()


if __name__ == "__main__":
    main()
