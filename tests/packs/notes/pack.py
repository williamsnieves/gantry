"""A pack with nothing of software in it, for tests: short texts that are checked before they are published."""
NAME = "notes"
GATES = ("fact-check", "tone", "editor")
SPECIALISTS = ("fact-check", "tone")
FINAL = "editor"
WORK_MODES = {"WRITING": "A text is being written or changed.", "READING": "Nothing is being written."}
SCOPES = {"ARTICLE": "A text for the public.", "NEWSLETTER": "A text sent to subscribers."}
TRIGGERS = {
    "CLAIM": ("a figure, a quote or a comparison a reader could check", "Fact check"),
    "VOICE": ("a new audience, or a text in the name of someone", "Tone"),
}
NOT_BUILDING = ("READING",)
DESIGN_TRIGGERS = ("CLAIM",)
HARD_TO_UNDO = {"SENT": "it is sent to people and cannot be called back"}
PATH_SIGNALS = (("CLAIM", "a published figure changed", lambda path: path.startswith("figures/")),)
PILLARS = (("truth", ("fact-check",), ("CLAIM",)),)


def gates(work_mode, scopes, triggers, lane, checks_passed, runnable=False):
    declared = {trigger["dimension"] for trigger in triggers}
    writing = work_mode == "WRITING"
    return {
        "fact-check": ("REQUIRED", "A reader could check what it says.", "CLAIM") if writing and "CLAIM" in declared
                      else ("NOT_TRIGGERED", "Nothing in it can be checked against a source.", ""),
        "tone": ("REQUIRED", "It speaks to someone new.", "VOICE") if writing and "VOICE" in declared
                else ("NOT_TRIGGERED", "The audience is the usual one.", ""),
        "editor": ("REQUIRED", "Reads the text and every report before it is published.", "PUBLISHING") if writing
                  else ("NOT_APPLICABLE", "Nothing is being written.", ""),
    }
