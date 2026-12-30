"""Übersicht der Setup-Dateien (.sto) im Setup-Ordner von iRacing: Anbieter, Auto, Strecke, Saison, Zweck und doppelte.

Alles steht nur in Ordner- und Dateinamen, und jeder Anbieter benennt anders. Was sich nicht erkennen lässt, bleibt leer. Die
Dateien werden nur gelesen, nie verschoben oder geändert.
"""

from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from collections import defaultdict
from pathlib import Path

from myraceengineer.setupsync import Found, Stat, scan

# Anbieter -> Wörter im Dateinamen oder in einem Ordner; das erste passende gilt
PROVIDERS: dict[str, tuple[str, ...]] = {
    "Coach Dave": ("cda", "coachdave", "coachdaveacademy"),
    "HYMO": ("hymo",),
    "Grid-and-Go": ("gng", "gridandgo"),
    "GO Setups": ("go", "gosetups"),
    "VRS": ("vrs",),
}
GARAGE61 = re.compile(r"^garage 61(?: - (.+))?$", re.IGNORECASE)

SEASON = re.compile(r"(?<![0-9a-z])(\d\d)s([1-4])(?![0-9])", re.IGNORECASE)
YEAR, QUARTER, WEEK = re.compile(r"^20(\d\d)$"), re.compile(r"^season ([1-4])$", re.IGNORECASE), re.compile(r"^week\b", re.IGNORECASE)

# Strecke -> (Namensteile, Kürzel). Namensteile zählen auch mitten im Wort, Kürzel nur als ganzes Wort. Das erste passende gilt.
TRACKS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Nürburgring Nordschleife": (("nurburgringcombined", "nordschleife", "gesamtstrecke"), ("nds", "nds24", "nec", "vln", "nls", "n24")),
    "Nürburgring": (("nurburg", "nuerburg", "nurbg", "nuerbg"), ("nurb", "nuerb", "nbr", "nbrwec")),
    "Adelaide": (("adelaide",), ()),
    "Aragón": (("aragon",), ()),
    "Barcelona": (("barcelona", "catalunya"), ("bar", "bcn")),
    "Barber": (("barbermotor",), ("barber",)),
    "Bathurst": (("bathurst", "barthurst", "mountpanorama"), ()),
    "Brands Hatch": (("brandshatch",), ("brands",)),
    "Charlotte": (("charlotte",), ()),
    "COTA": (("circuitoftheamericas",), ("cota",)),
    "Daytona": (("daytona",), ("day",)),
    "Detroit": (("detroit", "belleisle"), ()),
    "Donington": (("donington",), ()),
    "Fuji": (("fujiinternational", "fujispeedway"), ("fuji",)),
    "Hockenheim": (("hockenheim",), ("hoc",)),
    "Hungaroring": (("hungaroring",), ()),
    "Imola": (("imola", "enzoedinoferrari"), ("imo",)),
    "Indianapolis": (("indianapolis",), ("indy",)),
    "Interlagos": (("interlagos", "josecarlospace"), ()),
    "Jerez": (("jerez",), ()),
    "Knockhill": (("knockhill",), ()),
    "Laguna Seca": (("lagunaseca",), ("laguna",)),
    "Le Mans": (("lemans", "24heuresdumans"), ("lms",)),
    "Lédenon": (("ledenon",), ()),
    "Lime Rock": (("limerock",), ()),
    "Long Beach": (("longbeach",), ("lbgp",)),
    "Magny-Cours": (("magnycours",), ()),
    "Mexico City": (("mexico", "hermanosrodriguez"), ()),
    "Miami": (("miami",), ()),
    "Mid-Ohio": (("midohio",), ()),
    "Misano": (("misano",), ()),
    "Montreal": (("montreal", "gillesvilleneuve"), ()),
    "Monza": (("monza",), ("mon", "mza")),
    "Mosport": (("mosport", "canadiantire"), ("ctmp",)),
    "Motegi": (("motegi",), ()),
    "Mugello": (("mugello",), ()),
    "Navarra": (("navarra", "navarro"), ()),
    "Okayama": (("okayama",), ()),
    "Oschersleben": (("oschersleben", "ochersleben", "ocherslebe"), ()),
    "Oulton Park": (("oulton",), ()),
    "Phillip Island": (("phillipisland",), ()),
    "Portimão": (("portimao", "algarve"), ()),
    "Portland": (("portland",), ()),
    "Red Bull Ring": (("redbullring", "spielberg"), ("rbr",)),
    "Road America": (("roadamerica", "ramerica"), ()),
    "Road Atlanta": (("roadatlanta",), ("ratl",)),
    "Rudskogen": (("rudskogen",), ()),
    "Sachsenring": (("sachsenring",), ()),
    "Sebring": (("sebring",), ("seb",)),
    "Silverstone": (("silverstone",), ("sil",)),
    "Snetterton": (("snetterton",), ()),
    "Sonoma": (("sonoma",), ()),
    "Spa": (("francorchamps",), ("spa",)),
    "St. Petersburg": (("stpete", "saintpetersburg"), ()),
    "Summit Point": (("summitpoint",), ("smtr",)),
    "Suzuka": (("suzuka",), ()),
    "The Bend": (("thebend",), ("bend",)),
    "Thruxton": (("thruxton",), ()),
    "Tsukuba": (("tsukuba",), ()),
    "VIR": (("virginiainternational",), ("vir",)),
    "Watkins Glen": (("watkinsglen",), ("glen", "wgi")),
    "Winton": (("winton",), ()),
    "Zandvoort": (("zandvoort",), ()),
    "Zolder": (("zolder",), ()),
}

# Kürzel -> Labels, je Anbieter: Derselbe Buchstabe heißt nicht überall dasselbe. Bei Coach Dave ist E Endurance und S Sprint
# (steht in deren Anleitung), bei GO ist E Esport und S Safe (neuere Dateien schreiben es aus). HYMO erklärt seine Kürzel nicht;
# das Paket enthält "Consistent, E-Sports and Wet", und ältere Dateien schreiben Safe aus: also s = Safe, e = Esport, end = Endurance.
LABELS = ("quali", "sprint", "race", "endurance", "wet", "hybrid", "safe", "esport", "hdf", "mdf", "ldf", "lfm", "alternative")  # so stehen sie auch da
WORDS: dict[str, tuple[str, ...]] = {
    "q": ("quali",), "quali": ("quali",), "qualy": ("quali",), "qualifying": ("quali",), "r": ("race",), "race": ("race",),
    "sprint": ("sprint",), "endu": ("endurance",), "enduro": ("endurance",), "endurance": ("endurance",),
    "wet": ("wet",), "rain": ("wet",), "safe": ("safe",), "esport": ("esport",), "esports": ("esport",),
    "hdf": ("hdf",), "mdf": ("mdf",), "ldf": ("ldf",), "lfm": ("lfm",), "alt": ("alternative",), "alternative": ("alternative",),
}
OWN_WORDS: dict[str, dict[str, tuple[str, ...]]] = {
    "GO Setups": {"e": ("esport",), "s": ("safe",), "bis": ("alternative",)},
    "HYMO": {"sq": ("safe", "quali"), "sr": ("safe", "race"), "eq": ("esport", "quali"), "er": ("esport", "race"),
             "end": ("endurance",), "we": ("wet",), "rwet": ("race", "wet"), "wetr": ("race", "wet"), "wetq": ("quali", "wet")},
}
GO_HYBRID = re.compile(r"\b(?:q|r|endu) hybrid\b")  # nur hinter dem Zweck: Hybrid kommt auch in Autonamen vor
DOWNFORCE = re.compile(r"(high|medium|low)downforce")
COACH_DAVE = re.compile(r"^(w?)([qse])(c?)(\d\d)(safe)?$")  # WQ01SAFE; 02 ist eine andere Fassung, C heißt "Consistent"

# Ordner von iRacing -> Auto; alle anderen heißen wie ihr Ordner
CARS = {
    "acuraarx06gtp": "Acura ARX-06 GTP", "acuransxevo22gt3": "Acura NSX GT3 EVO 22",
    "amvantageevogt3": "Aston Martin Vantage GT3 EVO", "amvantagegt4": "Aston Martin Vantage GT4",
    "audir8lmsevo2gt3": "Audi R8 LMS EVO II GT3", "audirs3lmsgen2": "Audi RS 3 LMS TCR",
    "bmwlmdh": "BMW M Hybrid V8", "bmwm2csr": "BMW M2 CS Racing", "bmwm4gt3": "BMW M4 GT3", "bmwm4evogt4": "BMW M4 GT4 EVO", "bmwm4gt4": "BMW M4 GT4",
    "cadillacvseriesrgtp": "Cadillac V-Series.R GTP", "chevyvettez06rgt3": "Corvette Z06 GT3.R", "dallarap217": "Dallara P217",
    "ferrari296challenge": "Ferrari 296 Challenge", "ferrari296gt3": "Ferrari 296 GT3", "ferrari499p": "Ferrari 499P",
    "fordmustanggt3": "Ford Mustang GT3", "fordmustanggt4": "Ford Mustang GT4", "hyundaielantracn7": "Hyundai Elantra N TC",
    "lamborghinievogt3": "Lamborghini Huracán GT3 EVO", "lamborghinitemerariogt3": "Lamborghini Temerario GT3", "ligierjsp320": "Ligier JS P320",
    "mclaren570sgt4": "McLaren 570S GT4", "mclaren720sgt3": "McLaren 720S GT3",
    "mercedesamgevogt3": "Mercedes-AMG GT3 2020", "mercedesamggt4": "Mercedes-AMG GT4", "mx5 mx52016": "Mazda MX-5 Cup",
    "porsche718gt4": "Porsche 718 Cayman GT4", "porsche911cup": "Porsche 911 Cup (991)", "porsche992cup": "Porsche 911 Cup (992)",
    "porsche9922cup": "Porsche 911 Cup (992.2)", "porsche963gtp": "Porsche 963 GTP", "porsche992rgt3": "Porsche 911 GT3 R (992)", "toyotagr86": "Toyota GR86",
}


def _plain(text: str) -> str:
    """Klein und ohne Akzente: "Nürburgring" und "Nurburgring" sind dasselbe."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _plain(text))


def _provider(folders: list[str], stem: str) -> str:
    words = {*_words(stem), *("".join(_words(f)) for f in folders)}
    return next((name for name, keys in PROVIDERS.items() if words.intersection(keys)), "")


def _season(folders: list[str], stem: str) -> str:
    for text in (stem, *reversed(folders)):
        if m := SEASON.search(text):
            return f"{m[1]}S{m[2]}"
    for year, quarter in zip(folders, folders[1:]):
        if (y := YEAR.match(year)) and (q := QUARTER.match(quarter)):
            return f"{y[1]}S{q[1]}"
    return ""


def _track(folders: list[str], stem: str) -> str:
    for text in (*reversed(folders), stem):  # der Ordner ist verlässlicher als Kürzel im Dateinamen
        words = _words(text)
        joined = "".join(words)
        for name, (parts, codes) in TRACKS.items():
            if any(p in joined for p in parts) or set(words).intersection(codes):
                return name
    for before, after in zip(folders, folders[1:]):  # neue Strecke: bei zwei Ablagen steht fest, welcher Ordner sie nennt
        if SEASON.fullmatch(after):
            return before
        if WEEK.match(before) and _plain(after) != "all tracks":
            return after
    return ""


def _labels(provider: str, stem: str) -> list[str]:
    """Wofür das Setup gedacht ist, soweit der Name es sagt."""
    words, found = _words(stem), set[str]()
    known = {**WORDS, **OWN_WORDS.get(provider, {})}
    for word in words:
        if provider == "Coach Dave" and (m := COACH_DAVE.match(word)):
            found.add({"q": "quali", "s": "sprint", "e": "endurance"}[m[2]])
            found.update(label for label, on in (("wet", m[1]), ("safe", m[3] or m[5]), ("alternative", m[4] != "01")) if on)
        else:
            found.update(known.get(word) or (known.get(word[:-1]) if word[-1].isdigit() else None) or ())  # HYMO: eQ1, eQ2
    if provider == "GO Setups" and GO_HYBRID.search(" ".join(words)):
        found.add("hybrid")
    if m := DOWNFORCE.search("".join(words)):
        found.add(f"{m[1][0]}df")
    if provider == "HYMO" and "wet" in found and not found.intersection(("quali", "endurance")):
        found.add("race")  # neben Wet_Q und Wet_end liegt ein bloßes Wet
    if "endurance" in found or "sprint" in found:
        found.discard("race")  # sagt dann nichts Neues
    return [label for label in LABELS if label in found]


def describe(name: str) -> dict:
    """Was Pfad und Name eines Setups verraten; name ist der Pfad ab dem Setup-Ordner, mit /."""
    *folders, file = name.split("/")
    stem = file.rsplit(".", 1)[0]
    car, inside = (folders[0], folders[1:]) if folders else ("", [])
    group = next((m[1] or "" for f in inside if (m := GARAGE61.match(f))), "")
    inside = [f for f in inside if not GARAGE61.match(f)]  # der Name der Gruppe sagt nichts über das Setup
    provider = _provider(inside, stem)
    return {"name": stem, "folder": "/".join(folders), "car": CARS.get(car.casefold(), car), "provider": provider, "labels": _labels(provider, stem),
            "track": _track(inside, stem), "season": _season(inside, stem), "group": group}


class SetupFiles:
    """Merkt sich die Prüfsummen, damit beim nächsten Öffnen nur Neues gelesen wird."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._digests: dict[Path, tuple[Stat, str]] = {}

    def overview(self, root: Path | None) -> dict:
        """Alle Setups im Ordner; same ist die Nummer der Gruppe mit gleichem Inhalt, None = einmalig."""
        if root is None or not root.is_dir():
            return {"folder": str(root or ""), "found": False, "files": []}
        with self._lock:
            found = list(scan(root).values())
            same = self._same(root, found)
        files = [{**describe(f.name), "changed": f.stat[1] // 1_000_000, "same": same.get(f.name)} for f in found]
        return {"folder": str(root), "found": True, "files": files}

    def _same(self, root: Path, found: list[Found]) -> dict[str, int]:
        sizes: dict[int, list[Found]] = defaultdict(list)
        for f in found:
            sizes[f.stat[0]].append(f)
        equal: dict[str, list[str]] = defaultdict(list)
        known, self._digests = self._digests, {}
        for f in (f for group in sizes.values() if len(group) > 1 for f in group):  # nur gleich große können gleich sein
            path = root / f.name
            stat, digest = known.get(path, (None, ""))
            if stat != f.stat:
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    continue  # eben verschwunden oder gesperrt
            self._digests[path] = (f.stat, digest)
            equal[digest].append(f.name)
        groups = [names for names in equal.values() if len(names) > 1]
        return {name: number for number, names in enumerate(groups, 1) for name in names}
