"""Per-window prompts for Tela context windowing.

Tela v0.5.26 reads one prompt per context window from the ``--prompt`` text when beats are separated by
``||`` with whitespace on both sides (pack.cpp ``split_prompt_for_windows``). Extra windows repeat the last
beat, extra beats are dropped with a warning, and a single-window plan keeps the whole text, separators
included, as one prompt. The plugin therefore splits the prompts on blank lines here, joins them for Tela
and only accepts explicit window plans whose window count it can reproduce (pack.cpp ``plan_windows``).
"""

import re

SEPARATOR = "\n || \n"
MAIN_PROMPT_MODES = ("prefix", "ignore")


def split_window_prompts(text):
    """The non-empty paragraphs of `text`, one per context window; blank lines separate them."""
    if not isinstance(text, str):
        raise ValueError("Window Prompts must be text with one paragraph per context window.")
    beats = []
    for part in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        beat = "\n".join(line.strip() for line in part.strip().split("\n"))
        if beat:
            beats.append(beat)
    for index, beat in enumerate(beats, start=1):
        if "||" in beat:
            raise ValueError(f"Window prompt {index} contains `||`. Separate the windows with blank lines instead; "
                             "Tela would split the text at `||`.")
    if len(beats) < 2:
        raise ValueError("Enter at least two window prompts separated by blank lines, one paragraph per context window.")
    return beats


def compose_prompt(prompt, beats, main_prompt="prefix"):
    """The ``--prompt`` text Tela splits into beats; `prefix` puts the sampler prompt before each beat."""
    if main_prompt not in MAIN_PROMPT_MODES:
        raise ValueError("Main Prompt must be prefix or ignore.")
    main = (prompt or "").strip()
    if main_prompt == "prefix" and main:
        beats = [f"{main} {beat}" for beat in beats]
    return SEPARATOR.join(beats)


def latent_steps(frames):
    """H3 latent time steps for a pixel frame count on the 17k + 5 grid."""
    return (frames - 5) // 17 * 5 + 2


def snap_window_steps(window_frames):
    """Tela snaps Window Frames to the nearest 17k + 5 grid point, at least 39 frames (12 steps)."""
    return 5 * max(2, (window_frames - 5 + 8) // 17) + 2


def window_stride(window_steps, window_overlap):
    """Tela's stride between window starts in latent steps for a Window Overlap in pixel frames (0 = default)."""
    if window_overlap > 0:
        wanted = min(max(round(window_overlap * 5 / 17), 5), window_steps - 5)
        return min(max((window_steps - wanted + 2) // 5 * 5, 5), window_steps - 5)
    if window_steps >= 27:
        return window_steps - 12
    if window_steps == 22:
        return 15
    return max(5, (window_steps - 7) // 5 * 5)


def planned_window_count(frames, window_frames, window_overlap=0):
    """How many context windows Tela plans for an explicit Window Frames; 1 means the clip is not split."""
    total = latent_steps(frames)
    if total < 12 or (total - 2) % 5:
        return 1
    window = snap_window_steps(window_frames)
    if total <= window:
        return 1
    stride = window_stride(window, window_overlap)
    starts = list(range(0, total - window, stride))
    last = total - window
    if not starts or starts[-1] != last:
        starts.append(last)
    return len(starts)


def check_window_prompts(beats, frames, window_settings, force_single_pass=False):
    """Make sure Tela will split `beats` across explicit windows; returns a warning when the counts differ."""
    count = len(beats)
    if force_single_pass:
        raise ValueError("Tela Window Prompts needs several context windows, but Force Single Pass is on. Turn it off "
                         "and set Window Frames on Tela Window Settings.")
    settings = window_settings or {}
    window_frames = int(settings.get("window_frames") or 0)
    if window_frames <= 0:
        raise ValueError("Tela Window Prompts needs explicit windows: connect Tela Window Settings with Window Frames "
                         "above 0, for example 124 for a 243-frame clip. With automatic windowing Tela may render a "
                         "single pass and keep the `||` separators in the prompt.")
    planned = planned_window_count(frames, window_frames, int(settings.get("window_overlap") or 0))
    if planned < 2:
        raise ValueError(f"Window Frames {window_frames} covers the whole {frames}-frame clip in one window, so the "
                         f"{count} window prompts cannot be split. Lower Window Frames or lengthen the clip.")
    if planned != count:
        outcome = ("the last prompt repeats for the remaining windows." if count < planned
                   else "the trailing prompts are dropped.")
        return (f"Tela plans {planned} context windows for Window Frames {window_frames} on {frames} frames, but "
                f"{count} window prompts were given: {outcome}")
    return None
