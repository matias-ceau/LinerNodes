"""The reasons of the radio in French, for the screens of the phone. What is unknown stays."""

from __future__ import annotations

import re

_PLAYED = {
    "accordion": "de l'accordéon",
    "acoustic guitar": "de la guitare acoustique",
    "alto saxophone": "du saxophone alto",
    "baritone saxophone": "du saxophone baryton",
    "bass": "de la basse",
    "bass clarinet": "de la clarinette basse",
    "bass guitar": "de la basse",
    "bell": "des cloches",
    "cello": "du violoncelle",
    "clarinet": "de la clarinette",
    "congas": "des congas",
    "cornet": "du cornet",
    "double bass": "de la contrebasse",
    "drum machine": "de la boîte à rythmes",
    "drums": "de la batterie",
    "electric bass guitar": "de la basse électrique",
    "electric guitar": "de la guitare électrique",
    "electric piano": "du piano électrique",
    "electronic organ": "de l'orgue électronique",
    "flugelhorn": "du bugle",
    "flute": "de la flûte",
    "French horn": "du cor",
    "guitar": "de la guitare",
    "Hammond organ": "de l'orgue Hammond",
    "harmonica": "de l'harmonica",
    "harp": "de la harpe",
    "harpsichord": "du clavecin",
    "horn": "du cor",
    "keyboard": "des claviers",
    "marimba": "du marimba",
    "membranophone": "des percussions",
    "organ": "de l'orgue",
    "percussion": "des percussions",
    "piano": "du piano",
    "Rhodes piano": "du piano Rhodes",
    "saxophone": "du saxophone",
    "soprano saxophone": "du saxophone soprano",
    "synthesizer": "du synthétiseur",
    "tenor saxophone": "du saxophone ténor",
    "trombone": "du trombone",
    "trumpet": "de la trompette",
    "tuba": "du tuba",
    "vibraphone": "du vibraphone",
    "viola": "de l'alto",
    "violin": "du violon",
}
_DOES = {
    "performs": "joue",
    "conducts": "dirige",
    "arranged": "a fait les arrangements",
    "arranged the voices": "a arrangé les voix",
    "orchestrated": "a orchestré",
    "sings": "chante",
    "leads": "est en tête d'affiche",
    "leads the choir": "dirige le chœur",
    "leads the orchestra": "est premier violon",
    "claps": "tape des mains",
    "speaks": "parle",
}
_DID = "|".join(
    [*sorted(map(re.escape, _DOES), key=len, reverse=True), r"plays [\w -]+?"]
)
_WHOLE = {
    "To start with, one of yours.": "Pour commencer, un de vos favoris.",
    "To start with, as you asked.": "Pour commencer, comme demandé.",
    "Nothing leads on from there: one of yours.": "Rien ne suivait : un de vos favoris.",
    "Chosen by the listener for this playlist.": "Choisi pour cette playlist.",
}
_SENTENCES = tuple(
    (re.compile(said), french)
    for said, french in (
        (r'The same tune, "(.+)"\.', "Le même air, « {0} »."),
        (r"(.+) wrote both\.", "Les deux sont de la plume de {0}."),
        (r"Both are by (.+)\.", "Deux titres signés {0}."),
        (r"(.+) and (.+) are both (.+)\.", "{0} et {1}, c'est {2}."),
        (r"(.+) and (.+) are one and the same\.", "{0} et {1} ne font qu'un."),
        (r"Both came out on (.+?)\.", "Tous deux parus chez {0}."),
        (r"Both are (.+) and (.+)\.", "Les mêmes genres : {0} et {1}."),
        (r"Both are (.+)\.", "Le même genre : {0}."),
        (
            r"(.+) was a member of both (.+) and (.+)\.",
            "{0} a fait partie de {1} et de {2}.",
        ),
        (
            r"(.+) and (.+) were both members of (.+)\.",
            "{0} et {1} ont fait partie de {2}.",
        ),
        (r"(.+) was a member of (.+)\.", "{0} a fait partie de {1}."),
        (r"(.+) influenced (.+)\.", "{0} a influencé {1}."),
        (r"(.+) taught (.+)\.", "{0} a été le professeur de {1}."),
    )
)
_SOUNDS = {
    "calm": "calme",
    "driving": "énergique",
    "acoustic": "acoustique",
    "electronic": "électronique",
    "rough": "rugueux",
    "relaxed": "détendu",
    "restless": "agité",
    "instrumental": "instrumental",
    "danceable": "dansant",
}
_ALIKE = re.compile(
    r"They sound alike: (.+), (\d+) bpm\.|They sound alike: (\d+) bpm\."
)
_BOTH = re.compile(rf"(.+?) ({_DID}) on both\.")
_THEN = re.compile(rf"(.+?), who ({_DID}) on the one before, ({_DID}) here\.")


def french(why: str) -> str:
    """A reason in French, or as it was when no sentence is known for it."""
    if why in _WHOLE:
        return _WHOLE[why]
    if alike := _ALIKE.fullmatch(why):
        words = [_SOUNDS.get(w, w) for w in (alike[1] or "").split(", ") if w]
        beats = f"{alike[2] or alike[3]} battements par minute"
        return f"Deux sons proches : {', '.join([*words, beats])}."
    if both := _BOTH.fullmatch(why):
        return f"Sur les deux titres, {both[1]} {_does(both[2])}."
    if then := _THEN.fullmatch(why):
        return (
            f"{then[1]} {_does(then[2])} sur le titre d'avant, et {_does(then[3])} ici."
        )
    for said, words in _SENTENCES:
        if found := said.fullmatch(why):
            return words.format(*found.groups())
    return why


def _does(said: str) -> str:
    if said in _DOES:
        return _DOES[said]
    played = said.removeprefix("plays ")
    return f"joue {_PLAYED.get(played, f'({played})')}"


_ROLES = {
    "arranger": "arrangements",
    "background vocals": "chœurs",
    "choir vocals": "chœurs",
    "composer": "composition",
    "conductor": "direction",
    "drums (drum set)": "batterie",
    "engineer": "prise de son",
    "handclaps": "claquements de mains",
    "instrument arranger": "arrangements",
    "lead vocals": "chant",
    "lyricist": "paroles",
    "mixing": "mixage",
    "other vocals": "voix",
    "performing orchestra": "orchestre",
    "producer": "production",
    "programming": "programmation",
    "recording engineer": "prise de son",
    "remixer": "remix",
    "spoken vocals": "voix parlée",
    "strings": "cordes",
    "vocals": "chant",
    "writer": "écriture",
}


def role(does: str) -> str:
    """What somebody does on a record, as a noun. Empty when it is vague or unknown."""
    if does in _PLAYED:  # "de la basse" -> "basse"
        return re.sub(r"^(?:de la |de l'|du |des )", "", _PLAYED[does])
    return _ROLES.get(does, "")
