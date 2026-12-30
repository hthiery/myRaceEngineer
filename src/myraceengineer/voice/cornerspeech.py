"""Kurvennamen, die Piper im Deutschen falsch liest, als Lautschrift.

Piper spricht den Teil zwischen [[ und ]] so, wie er dasteht. Verwendet werden nur Laute, die eine deutsche Stimme
kennt; die Betonung steht wie bei eSpeak NG direkt vor dem Vokal. Was hier fehlt, wird gelesen wie geschrieben.
"""

from __future__ import annotations

_CURVA, _BEND, _KURVE = "kˈʊɾvɑː", "bˈɛnt", "kˈʊɐvə"

SOUNDS_DE = {
    # Nürburgring
    "Antoniusbuche": "antˈoːniːʊsbˌuːxə",
    "Aremberg": "ˈɑːrəmbˌɛɾk",
    "Caracciola-Karussell": "kˌaratʃˈoːlɑː kˌɑrʊsˈɛl",
    "Klostertal": "klˈoːstɜtˌɑːl",
    "Mutkurve": "mˈuːtkʊɐvə",
    "Michelin-Kurve": f"mˈɪʃəlˌiːn {_KURVE}",
    "NGK-Schikane": "ˌɛnɡeːkˈɑː ʃiːkˈɑːnə",
    "Valvoline Kurve": f"vˈalvoːlˌiːn {_KURVE}",
    "Yokohama-S": "jˌoːkoːhˈɑːmɑː ˈɛs",
    # Red Bull Ring, Hockenheim
    "Mercedes": "mɛɾtsˈeːdəs",
    "Red Bull Mobile": "rˈɛt bˈʊl mˈoːbaɪl",
    # Interlagos
    "Bico de Pato": "bˈiːkuː dʒiː pˈɑːtuː",
    "Curva do Sol": f"{_CURVA} duː sˈɔl",
    "Descida do Lago": "deːsˈiːdɑː duː lˈɑːɡuː",
    "Esse": "ˈɛsiː",
    "Ferradura": "fɛhadˈuːrɑː",
    "Junção": "ʒʊnsˈaʊŋ",
    "Laranjinha": "laranʒˈiːnjɑː",
    "Mergulho": "mɛɾɡˈuːljuː",
    "Pinheirinho": "pɪnjeːrˈiːnjuː",
    "S do Senna": "ˈɛsiː duː sˈɛnɑː",
    # Monza
    "Curva Biassono": f"{_CURVA} biːasˈoːnoː",
    "Curva Parabolica": f"{_CURVA} parabˈoːliːkɑː",
    "Curva del Serraglio": f"{_CURVA} dɛl sɛrˈaljoː",
    "Prima Curva di Lesmo": f"prˈiːmɑː {_CURVA} diː lˈɛsmoː",
    "Prima Variante": "prˈiːmɑː varjˈanteː",
    "Seconda Curva di Lesmo": f"seːkˈɔndɑː {_CURVA} diː lˈɛsmoː",
    "Seconda Variante": "seːkˈɔndɑː varjˈanteː",
    "Variante Ascari": "varjˈanteː ˈaskariː",
    # Brands Hatch
    "Clark Curve": "klˈɑːɾk kˈœɾf",
    "Dingle Dell": "dˈɪŋɡəl dˈɛl",
    "Graham Hill Bend": f"ɡrˈeːəm hˈɪl {_BEND}",
    "Hawthorn Bend": f"hˈɔsɔɾn {_BEND}",
    "Paddock Hill Bend": f"pˈɛdək hˈɪl {_BEND}",
    "Sheene's": "ʃˈiːns",
    "Stirling's": "stˈœɾlɪŋs",
    "Surtees": "sˈœɾtiːs",
    # Road America, Road Atlanta
    "Bill Mitchell Bend": f"bˈɪl mˈɪtʃəl {_BEND}",
    "Canada Corner": "kˈɛnədɑː kˈɔɾnɜ",
    "Kettle Bottoms": "kˈɛtəl bˈɔtəms",
    "Moraine Sweep": "moːrˈeːn svˈiːp",
    "The Bend": f"zə {_BEND}",
    "The Carousel": "zə kˌɛrəsˈɛl",
    "The Esses": "zə ˈɛsəs",
    "The Kink": "zə kˈɪŋk",
    # Spa
    "Blanchimont": "blˌaŋʃiːmˈɔŋ",
    "Bruxelles": "brʏsˈɛl",
    "Courbe Paul Frere": "kˌʊɾp pˈɔl frˈɛːɾ",
    "Double Gauche": "dˌuːblə ɡˈoːʃ",
    "Eau Rouge": "oː rˈuːʃ",
    "La Source": "lɑː sˈʊɾs",
    "Les Combes": "leː kˈɔmp",
    "Les Fagnes": "leː fˈanj",
    "Raidillon": "rˌɛdiːjˈɔŋ",
    "Speaker's Corner": "spˈiːkɜs kˈɔɾnɜ",
    "Stavelot": "stˌavəlˈoː",
}


def sounds(text: str, lang: str) -> str | None:
    """Lautschrift, wenn die Ansage genau so ein Name ist."""
    return f"[[ {SOUNDS_DE[text]} ]]" if lang == "de" and text in SOUNDS_DE else None
