"""Synthetic charts for the isolated Qt window and raster regression tests."""
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle


def figure(kind, dpi=100, dark=False):
    fig = Figure(figsize=(6.4, 3.6), dpi=dpi, facecolor="#181818" if dark else "white")
    axes = fig.add_subplot()
    axes.set_axis_off()
    if kind in ("line", "crossed"):
        axes.plot([0, 1, 2, 3, 4, 5], [4, 1, 6, 11, 7, 9], color="#2186cc", linewidth=2)
        if kind == "crossed":
            axes.plot([0, 5], [10, 2], color="red", linewidth=2)
    elif kind == "bars":
        axes.bar(range(7), [9, 11, 8, 5, 2, 8, 3], width=0.6, color="teal")
    else:
        for x, low in enumerate([4, 1, 5, 7, 6, 10, 9, 8]):
            color = "#21b38b" if x % 3 else "#df4242"
            axes.vlines(x, low, low + 5, color=color, linewidth=1.4)
            axes.add_patch(Rectangle((x-0.23, low+1), 0.46, 3, edgecolor=color,
                                     facecolor=fig.get_facecolor() if x%2 else color))
    return fig
