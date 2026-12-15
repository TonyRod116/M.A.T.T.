"""Local interpretation of explicit voice settings. No model calls."""

import re


MODEL_NAMES = {
    "astra": "gpt-6.2-astra", "astra 6 2": "gpt-6.2-astra",
    "gpt 6 2 astra": "gpt-6.2-astra", "gpt 6 astra": "gpt-6-astra",
    "sol": "gpt-6.2-sol", "sol 6 2": "gpt-6.2-sol",
    "gpt 6 2 sol": "gpt-6.2-sol", "gpt 6 1 sol": "gpt-6.1-sol",
    "gpt 6 sol": "gpt-6-sol",
    "terra": "gpt-6.1-terra", "terra 6 1": "gpt-6.1-terra",
    "gpt 6 1 terra": "gpt-6.1-terra", "gpt 5 6 terra": "gpt-5.6-terra",
    "luna": "gpt-6-luna", "gpt 6 luna": "gpt-6-luna",
    "opus": "claude-opus-5-5", "opus 5 5": "claude-opus-5-5",
    "claude opus": "claude-opus-5-5", "claude opus 5 5": "claude-opus-5-5",
    "claude ops": "claude-opus-5-5", "claude ops 5 5": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5", "sonnet 5 5": "claude-sonnet-5-5",
    "claude sonnet": "claude-sonnet-5-5", "claude sonnet 5 5": "claude-sonnet-5-5",
}
EFFORT_NAMES = {
    "bajo": "low", "medio": "medium", "alto": "high", "maximo": "max",
    "muy alto": "xhigh", "extra high": "xhigh", "maximum": "max",
    **{value: value for value in ("low", "medium", "high", "xhigh", "max", "ultra")},
}
AUTO = {"auto", "automatic", "automatico"}
EFFORT = "|".join(sorted(EFFORT_NAMES.keys() | AUTO, key=len, reverse=True))
SETTING_VERB = r"cambia(?:me|te)?|pon(?:me)?|ajusta|sube|baja|pasa|usa|change|switch|set|use"
EFFORT_CLAUSE = (
    rf"(?:(?:y|and|con|with) )?(?:(?:{SETTING_VERB}) )?(?:(?:el )?esfuerzo|(?:the )?effort)"
    rf" (?:(?:a|al|en|to) )?({EFFORT})"
)
MODEL_FAMILY = r"(?:gpt|astra|sol|terra|luna|claude|opus|sonnet|gemini|antigravity|grok|venice|deepseek|qwen)"


def voice_settings(words):
    """Return a local command only for a complete settings request."""
    words = re.sub(r"^(?:(?:quiero que (?:me )?)|(?:please ))", "", words)
    if re.fullmatch(r"(?:(?:vuelve|volver) a automatico|reset (?:model and effort|settings))", words):
        return "/configure model=auto effort=auto"
    effort_only = re.fullmatch(EFFORT_CLAUSE, words)
    if effort_only:
        value = effort_only[1]
        return f"/configure effort={EFFORT_NAMES.get(value, 'auto')}"
    model_request = re.fullmatch(
        rf"(?:(?:{SETTING_VERB}) (?:(?:el |the |de )?(?:modelo|model) )?(?:(?:a|to|al) )?|"
        r"(?:modelo|model) )(.+)", words
    )
    if not model_request:
        return None
    model_text = model_request[1]
    effort = re.search(rf" (?:{EFFORT_CLAUSE}|({EFFORT}))$", model_text)
    effort_value = (effort[1] or effort[2]) if effort else None
    if effort:
        model_text = model_text[:effort.start()]
    model = MODEL_NAMES.get(model_text)
    if model is None and model_text in AUTO:
        model = "auto"
    if not model:
        if (re.match(rf"^(?:{SETTING_VERB}) (?:(?:el |the |de )?(?:modelo|model)) (?:a|to|al) ", words)
                or re.match(rf"^{MODEL_FAMILY}(?: |$)", model_text)):
            return "/configure model=unavailable"
        return None
    command = "/configure model=" + model
    if effort_value:
        command += " effort=" + EFFORT_NAMES.get(effort_value, "auto")
    return command


def opening_settings(words):
    """Consume an explicit provider, model and effort at the start of a new request."""
    match = re.match(r"^(?:con|with|usando|using) (.+)", words)
    if not match:
        return 0, {}
    spoken = match[1]
    choices = {"codex": {"provider": "openai"}, "claude": {"provider": "claude"},
               "gemini": {"provider": "gemini"}, "antigravity": {"provider": "gemini"}}
    for label, model in MODEL_NAMES.items():
        choices[label] = {"model": model, "provider": "claude" if model.startswith("claude-") else "openai"}
        if model.startswith("gpt-"):
            choices["codex " + label] = choices[label]
    choice = next((name for name in sorted(choices, key=len, reverse=True)
                   if spoken == name or spoken.startswith(name + " ")), None)
    if choice is None:
        if re.match(rf"^{MODEL_FAMILY}(?: |$)", spoken):
            return 0, {"unavailableModel": True}
        return 0, {}
    settings = dict(choices[choice])
    length = match.start(1) + len(choice)
    if re.match(r" [0-9]", words[length:]):
        return 0, {"unavailableModel": True}
    effort = re.match(rf" (?:(?:con |with )?(?:esfuerzo|effort) )?({EFFORT})(?= |$)", words[length:])
    if effort:
        if effort[1] in EFFORT_NAMES:
            settings["effort"] = EFFORT_NAMES[effort[1]]
        length += effort.end()
    return len(words[:length].split()), settings
