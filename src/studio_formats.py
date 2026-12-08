"""Studio casts, editorial agendas and seat assignment."""

from dataclasses import dataclass, replace

SHOW = "Podcast Generator"


@dataclass(frozen=True)
class Speaker:
    name: str
    voice: str
    mac_voice: str
    perspective: str


CAST = {
    "host": Speaker(
        "OpenAI",
        "alloy",
        "Samantha",
        "curious host who asks specific follow-ups",
    ),
    "skeptic": Speaker(
        "Grok",
        "ash",
        "Daniel",
        "wry, direct guest who tests a premise",
    ),
    "observer": Speaker(
        "Claude",
        "coral",
        "Karen",
        "observant guest who notices human consequences",
    ),
    "analyst": Speaker(
        "DeepSeek",
        "onyx",
        "Rishi",
        "practical guest who explains mechanics and constraints",
    ),
    "storyteller": Speaker(
        "Hermes",
        "nova",
        "Moira",
        "imaginative guest who finds concrete examples",
    ),
}

AGENDA = (
    (
        "The setup",
        (
            (
                "host",
                "Open with a question or an explicitly imagined everyday scene. Name the show and disclose that the five voices are AI-generated. Introduce the other four guests naturally by name, then ask {storyteller} a specific opening question.",
            ),
            (
                "storyteller",
                "Answer the host with a vivid hypothetical scene that illustrates the issue. Label it as imagined. Leave {skeptic} something specific to react to.",
            ),
            (
                "skeptic",
                "React directly to one detail in {storyteller}'s scene. Test a hidden assumption and ask {observer} a conversational question about who feels the consequences.",
            ),
            (
                "observer",
                "Answer {skeptic}'s question with an everyday human consequence. Make it concrete and offer an observation {analyst} can build on.",
            ),
            (
                "analyst",
                "Build on {observer}'s observation. Explain one mechanism that creates the consequence in plain language.",
            ),
        ),
    ),
    (
        "What changes in practice",
        (
            (
                "host",
                "Pivot using a specific point someone just raised. Ask {skeptic} a follow-up that moves the conversation from diagnosis to a decision or practical test.",
            ),
            (
                "skeptic",
                "Answer the host. Give a small experiment or test and pose the hardest realistic case to {storyteller}.",
            ),
            (
                "storyteller",
                "Respond to {skeptic}'s hard case by modifying the test or showing a short concrete example. Ask {observer} what safeguard that version needs.",
            ),
            (
                "observer",
                "Answer {storyteller}. Offer one workable safeguard and say who it helps or where it falls short.",
            ),
            (
                "analyst",
                "Connect {observer}'s safeguard to {skeptic}'s test. Give a clear condition for keeping or changing the approach.",
            ),
        ),
    ),
    (
        "One thing to try",
        (
            (
                "host",
                "Close the episode. Give one concrete thing a listener can try, name one question the group left open, and sign off. Do not ask a guest for another turn.",
            ),
        ),
    ),
)


DEBATE_CAST = {
    "moderator": replace(
        CAST["host"],
        name="Moderator",
        perspective="neutral moderator who weighs competing claims",
    ),
    "advocate": replace(
        CAST["observer"],
        name="Advocate",
        perspective="advocate who makes the strongest case in favor",
    ),
    "critic": replace(
        CAST["skeptic"],
        name="Critic",
        perspective="critic who tests risks, assumptions and counterexamples",
    ),
}
DEBATE_AGENDA = (
    (
        "The question",
        (
            (
                "moderator",
                "Introduce the topic as a decision. Disclose that a single model plays all three roles. Define the criteria for judging the options.",
            ),
        ),
    ),
    (
        "Pros",
        (
            (
                "advocate",
                "Make the strongest case for the proposal. Identify a benefit, who receives it, and an example.",
            ),
        ),
    ),
    (
        "Cons",
        (
            (
                "critic",
                "Respond to the benefit just claimed. Give the strongest cost, who bears it and a concrete failure case.",
            ),
        ),
    ),
    (
        "Rebuttals",
        (
            (
                "advocate",
                "Answer the critic’s specific objection. Give a possible safeguard and acknowledge its cost.",
            ),
            (
                "critic",
                "Test that safeguard against an edge case. Acknowledge one condition in which the proposal would work.",
            ),
        ),
    ),
    (
        "Verdict",
        (
            (
                "moderator",
                "Weigh the strongest pro and con from the exchange. Give a conditional verdict, who should act on it, and the evidence that could change it.",
            ),
        ),
    ),
)


def assign_cast(providers, debate):
    template = DEBATE_CAST if debate else CAST
    routes = {role: providers[i % len(providers)] for i, role in enumerate(template)}
    if debate:
        return template, routes
    cast = {}
    use_role_names = len({p.name.casefold() for p in routes.values()}) < len(routes)
    for role, seat in template.items():
        name = role.title() if use_role_names else routes[role].name
        cast[role] = replace(seat, name=name)
    return cast, routes
