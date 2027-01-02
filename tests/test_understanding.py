"""Frei formulierte Fragen verstehen, ohne Mikrofon."""


import pytest

from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.friends import call_names
from myraceengineer.live import LiveSession
from myraceengineer.phrases import TEXT
from myraceengineer.understanding import INTENTS, Dialog, understand, words
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.gaps import CarState

SAID = {
    "de": {
        "fuel": ["Wie viel Sprit hab ich noch?", "Reicht der Tank noch?", "Komm ich mit dem Benzin hin?", "Wie viele Runden noch mit dem Sprit?", "Muss ich nochmal tanken oder reicht der Sprit?",
                 "Wie ist der Spritstand", "Sag mal, wie lange hält der Sprit denn noch?", "Wie weit komme ich mit dem Tank", "Ist genug Kraftstoff drin?", "Wie viel muss ich noch tanken?", "Muss ich bis zum Ziel noch tanken?", "Wie viel tanken bis ins Ziel?", "Muss ich noch tanken?"],
        "position": ["Auf welchem Platz bin ich?", "Welche Position hab ich gerade?", "Wo liege ich im Rennen?", "Der Wievielte bin ich?", "Wo bin ich gerade?", "Platz?", "Der wie vielte bin ich"],
        "last_lap": ["Wie war die letzte Runde?", "Was war meine Rundenzeit?", "Sag mir die Zeit der letzten Runde", "Wie war die Runde?", "Wie schnell war die letzte Runde?", "Was bin ich für eine Zeit gefahren?"],
        "time_left": ["Wie lange noch?", "Wie viele Runden noch?", "Wie lange geht das Rennen noch?", "Wie viel Zeit ist noch übrig?", "Wann ist das Rennen zu Ende?", "Wie viele Runden sind es noch?", "Ist das Rennen bald vorbei?", "Wie lang geht das Rennen noch?", "Was kommt noch?"],
        "start": ["Wann startet das Rennen?", "Wann ist der Start?", "Wann geht es los?", "Wann geht's los?", "Wann geht das Rennen los?", "Wann beginnt das Rennen?", "Wann fängt das Rennen an?", "Wie lange noch bis zum Start?",
                  "Wie viele Minuten noch bis zum Start?", "Rennstart", "Wann starten wir?", "Wann ist Rennbeginn?", "Um wie viel Uhr startet das Rennen?"],
        "clock": ["Uhrzeit", "Wieviel Uhr ist es?", "Wie viel Uhr ist es gerade?", "Wie spät ist es?", "Sag mir mal die Uhrzeit", "Uhr Zeit"],
        "ahead": ["Wer ist vor mir?", "Wie groß ist der Abstand nach vorne?", "Wie weit ist der Vordermann weg?", "Was macht der vor mir?", "Wie weit zum Nächsten?"],
        "behind": ["Wer ist hinter mir?", "Wie weit ist der hinter mir weg?", "Kommt von hinten jemand?", "Abstand zum Hintermann"],
        "corner": ["Was ist mit der nächsten Kurve?", "Gib mir einen Tipp für die Kurve", "Wo muss ich in der nächsten Kurve bremsen?"],
        "stint": ["Wann ist Fahrerwechsel?", "Wie lange noch bis zum Fahrerwechsel?", "Wann bin ich dran?", "Wer fährt als nächstes?", "Wie lange geht mein Stint noch?", "Um wie viel Uhr ist Fahrerwechsel?"],
        "damage": ["Was ist kaputt?", "Hab ich einen Schaden?", "Ist das Auto beschädigt?", "Wie lange dauert die Reparatur?", "Wie viel Schaden hab ich?", "Ist am Auto was kaputt?",
                   "Was ist mit dem Auto los?", "Ist der Motor zu heiß?", "Muss ich reparieren?", "Ist das Auto noch in Ordnung?", "Zustand", "Zustand des Fahrzeugs", "Wie ist der Zustand vom Auto?", "Fahrzeugzustand"],
        "repeat": ["Wiederhole das", "Kannst du das wiederholen?", "Kannst du das nochmal sagen?", "Sag das nochmal", "Wie bitte?", "Was hast du gesagt?", "Das hab ich nicht verstanden", "Noch einmal bitte", "Was?"],
        "incidents": ["Wie viele Incidents haben wir?", "Wie viele Zwischenfälle hab ich?", "Wie viele x haben wir?", "Incidents?", "Wieviele Incidents", "inzidenz", "wieviele inzidenz haben wir"],
        "weather": ["Wie wird das Wetter?", "Regnet es?", "Ist die Strecke nass?", "Kommt noch Regen?", "Wie warm ist die Strecke?", "Brauche ich Regenreifen?", "Zustand der Strecke", "Wie ist der Streckenzustand?", "Wird es nass?"],
        "ffb": ["Wie stark ist das Force Feedback?", "Force Feedback", "Wie ist das FFB eingestellt?", "Wie hoch ist die Lenkkraft?", "Wie stark ist mein Lenkrad eingestellt?", "Wie stark ist die Lenkung?",
                "wie stark ist das vorige feedback", "ist das fort feedback zu stark", "wie stark ist das f b", "wo ist die lenk kraft"],  # so hört es Vosk
        "clipping": ["Habe ich Clipping?", "Clipping", "Wie viel Clipping hab ich gerade?", "Clippt das Force Feedback?", "klipp das vorige feedback", "klipp das lenkrad"],
        "name": ["Wie heißt du?", "wie heisst du", "Wie ist dein Name?", "Wer bist du?", "Wie heißt du eigentlich?"],
        "food": ["Was hast du gegessen?", "Was hast du heute gegessen?"],
        "everything": ["Was ist die Antwort auf alles?", "Antwort auf alles"],
        "quiet_on": ["Sei mal ruhig", "Funkstille bitte", "Halt die Klappe!", "Jetzt nicht reden", "Lass mich in Ruhe", "Kannst du bitte mal still sein?", "Hör auf zu reden", "Kannst du bitte nicht reden?", "Rede weniger", "Du redest mir zu viel", "Das ist mir zu viel", "Mir ist das zu viel", "Red nicht so viel, du nervst"],
        "quiet_off": ["Du darfst wieder reden", "Funkstille beenden", "Du kannst jetzt wieder sprechen", "Keine Funkstille mehr", "Sei nicht mehr ruhig", "Kannst du da reden", "Kannst du wieder reden?"],
        "pit": ["Vier neue Reifen bitte", "Nicht tanken", "Volltanken bitte", "Mach die Scheibe sauber", "Keine Reparatur", "Tank voll machen", "Regenreifen bitte"],
    },
    "en": {
        "fuel": ["How much fuel do I have left?", "Is the fuel enough?", "How many laps of fuel are left?", "Will I make it with this tank?", "Do I need to refuel?"],
        "position": ["What position am I in?", "Where am I?", "What place am I?"],
        "last_lap": ["How was my last lap?", "What was my lap time?", "Tell me the last lap"],
        "time_left": ["How long to go?", "How many laps left?", "How much time is left?"],
        "start": ["When does the race start?", "When do we start?", "How long until the start?", "What time does the race start?", "When does it begin?"],
        "clock": ["What time is it?", "What's the time?", "Tell me the time of day"],
        "ahead": ["Who is ahead of me?", "What's the gap to the car in front?", "How far is the guy ahead?"],
        "behind": ["Who is behind me?", "What's the gap behind?", "Is someone chasing me?"],
        "corner": ["Any tip for the next corner?", "What about the next turn?"],
        "stint": ["When is the driver change?", "When am I up?", "Who drives next?", "How long is my stint?"],
        "damage": ["Is the car damaged?", "Do I have any damage?", "How long are the repairs?", "What is broken?", "How long will the repair take?", "Do I need repairs?", "Condition of the car", "What is the car's condition?"],
        "repeat": ["Say again", "Can you repeat that?", "What did you say?", "What?"],
        "incidents": ["How many incidents do we have?", "How many x do I have?"],
        "weather": ["How is the weather?", "Is it raining?", "Is the track wet?", "Do I need wet tyres?", "How are the track conditions?"],
        "ffb": ["How strong is the force feedback?", "What is my FFB setting?", "How strong is the wheel?"],
        "clipping": ["Do I have any clipping?", "Is the force feedback clipping?", "How much clipping?"],
        "name": ["What is your name?", "Who are you?"],
        "food": ["What did you eat?"],
        "everything": ["What is the answer to everything?"],
        "quiet_on": ["Be quiet please", "Stop talking", "Radio silence", "You talk too much"],
        "quiet_off": ["You can talk again", "End radio silence"],
        "pit": ["Change the tyres", "Don't refuel", "No repairs"],
    },
}
MISHEARD = {"Wie viel Spritt": "fuel", "wer ist mein vorder mann": "ahead", "hinter Mann": "behind", "nächste Kurwe": "corner", "Auf welcher Posizion": "position",
            "wann ist Fahrer Wechsel": "stint", "letzte Runte": "last_lap", "Funk stille": "quiet_on"}


@pytest.mark.parametrize(("lang", "intent", "text"), [(lang, i, t) for lang, all_ in SAID.items() for i, texts in all_.items() for t in texts])
def test_free_wording(lang, intent, text):
    heard = understand(text, lang)
    assert (heard.kind, heard.intents) == ("sure", (intent,)), heard


@pytest.mark.parametrize(("text", "intent"), MISHEARD.items())
def test_misheard_words_are_asked_or_understood_but_never_something_else(text, intent):
    heard = understand(text, "de")
    assert heard.kind != "unknown" and heard.intents == (intent,), heard


@pytest.mark.parametrize("text", ["", "?!", "Äh", "Hallo", "Das war gut", "Mir ist warm", "Danke dir", "Ich habe Hunger", "Das war knapp", "Mist, verbremst",
                                  "Ich geh gleich schlafen", "Was gibt es zu essen", "Ich hole mir gleich einen Kaffee", "Das war ein schöner Abend gestern", "Wie viel ist zu viel", "Der spinnt doch", "Ja", "Nein"])
def test_other_talk_is_not_guessed(text):
    assert understand(text, "de").kind == "unknown"


def test_two_topics_are_asked_back_and_one_word_settles_it():
    dialog = Dialog()
    heard = dialog.hear("Wie ist der Abstand?", "de", 0)
    assert heard.kind == "ask" and set(heard.intents) == {"ahead", "behind"}
    assert dialog.hear("hinten", "de", 3).intents == ("behind",)
    assert dialog.hear("Hat der Vordermann noch genug Sprit?", "de", 5).kind == "ask"
    assert dialog.hear("nein", "de", 6).kind == "no"
    assert dialog.hear("nein", "de", 7).kind == "unknown"  # die Rückfrage ist erledigt


def test_yes_confirms_only_while_the_question_is_open():
    for later, kind in ((5, "sure"), (60, "unknown")):
        dialog = Dialog()
        assert dialog.hear("Wie schnell?", "de", 0).kind == "ask"
        assert dialog.hear("ja genau", "de", later).kind == kind
    dialog = Dialog()
    dialog.hear("Wie schnell?", "de", 0)
    assert dialog.hear("Nein, wie viel Sprit?", "de", 1).intents == ("fuel",)  # gleich das Richtige gesagt


def test_languages_and_texts_match():
    assert INTENTS["de"].keys() == INTENTS["en"].keys()
    for lang, intents in INTENTS.items():
        assert all(f"it_{i}" in TEXT[lang] for i in intents)
        assert all(words(p) for hints in intents.values() for _, phrases in hints for p in phrases)


def session(lang="de"):
    said = []
    return LiveSession(engineer=RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts=ALL_CALLOUTS)), said


@pytest.mark.parametrize("lang", ["de", "en"])
def test_every_intent_answers_even_without_data(lang):
    for intent, texts in SAID[lang].items():
        live, said = session(lang)
        heard, answer = live.on_spoken(texts[0])
        assert heard.intents == (intent,) and answer and said == [answer] and "{" not in answer


def test_spoken_silence_does_not_toggle():
    live, said = session()
    assert live.on_spoken("Sei ruhig")[1] == live.on_spoken("Funkstille")[1] == "Funkstille." and live.engineer.quiet
    assert live.on_spoken("Wer ist vor mir?")[1] in said  # Antworten kommen trotzdem
    live.on_spoken("Du darfst wieder reden")
    live.on_spoken("Du darfst wieder reden")
    assert not live.engineer.quiet


def test_stand_is_not_taken_for_zustand():
    assert "damage" not in understand("Wie ist der Stand?", "de").intents


def test_ruhe_alone_is_confirmed_first():
    for text in ("Wie viel Ruhe ist es", "Ruhe", "Klappe"):
        live, _ = session()
        heard, answer = live.on_spoken(text)
        assert (heard.kind, heard.intents, answer) == ("ask", ("quiet_on",), "Meinst du Funkstille?") and not live.engineer.quiet
    live.on_spoken("ja")
    assert live.engineer.quiet


def test_repeats_the_last_callout_but_nothing_fleeting():
    live, said = session()
    assert live.on_spoken("Wie bitte?")[1] == "Bisher habe ich nichts gesagt."
    live.engineer.answer_clock(14, 5)
    live.on_spoken("Bla")  # "nicht verstanden" ist keine Ansage zum Wiederholen
    live.engineer.on_spotter(["left"])
    assert said[-1] == "Links!"
    for _ in range(2):
        assert live.on_spoken("Wiederhole das")[1] == "Zuletzt: Es ist 14 Uhr 5."


def test_incidents_and_weather():
    eng = session()[0].engineer
    status = {"count": 12, "given": 0, "at": 17, "kind": "drive", "left": 5}
    assert eng.answer_incidents(3, None) == "3 Incidents." and eng.answer_incidents(0, None).startswith("Ohne Incident")
    assert eng.answer_incidents(3, status) == "12 Incidents. Noch 5 bis zur nächsten Strafe."  # im Team zählen alle
    assert eng.answer_incidents(3, {**status, "kind": "dq"}).endswith("bis zur Disqualifikation.")
    assert eng.answer_incidents(None, None).startswith("Dazu fehlen")
    dry = {"wetness": 1, "rain": False, "verdict": None, "track_temp": 23.6, "air_temp": 18.0}
    assert eng.answer_weather(dry) == "Es regnet nicht. Strecke trocken. Der Asphalt hat 24 Grad."
    wet = eng.answer_weather({**dry, "wetness": 5, "rain": True, "verdict": "wrong_dry", "track_temp": None})
    assert wet == "Es regnet. Achtung, falsche Reifen: Strecke nass, Regenreifen wären richtig."
    assert eng.answer_weather({**dry, "wetness": None, "track_temp": None}) == "Es regnet nicht."


def test_answers():
    eng = session()[0].engineer
    fuel = {"laps_left": 7.42, "level": 20.0, "to_add": 3.0}
    assert eng.answer_fuel(fuel) == "Sprit für 7,4 Runden. Bis ins Ziel fehlen 3,0 Liter."
    assert eng.answer_fuel({**fuel, "to_add": 0}).endswith("Reicht bis ins Ziel.") and eng.answer_fuel({**fuel, "to_add": None}) == "Sprit für 7,4 Runden."
    assert eng.answer_fuel({**fuel, "laps_left": None}).startswith("Im Tank sind 20 Liter.")
    assert eng.answer_last_lap(90.4, 90.0) == "Letzte Runde 1 Minute 30,4. 4 Zehntel hinter deiner Bestzeit."
    assert eng.answer_last_lap(90.0, 90.0).endswith("Das ist deine Bestzeit.")
    assert [eng.answer_time_left(*x) for x in ((1500, None), (20, None), (900, 5), (900, 1), (None, None))] == [
        "Noch 25 Minuten.", "Noch etwa eine Minute.", "Noch 5 Runden.", "Das ist die letzte Runde.", "Diese Session hat kein festes Ende."]
    assert [eng.answer_clock(*x) for x in ((14, 5), (9, 0), (1, 30))] == ["Es ist 14 Uhr 5.", "Es ist 9 Uhr.", "Es ist ein Uhr 30."]
    english = session("en")[0].engineer
    assert [english.answer_clock(*x) for x in ((14, 5), (1, 0))] == ["It is 14:05.", "It is 1:00."]
    assert eng.answer_damage([], 0, 0) == "Es sind keine Schäden gemeldet." and eng.answer_damage(None, 0, 0).startswith("Dazu fehlen")
    assert eng.answer_damage([("repair", None), ("water", 121.6)], 42.3, 10) == (
        "Schaden am Auto, das muss repariert werden. Wasser zu heiß, 122 Grad! Raus aus dem Windschatten. Reparatur, 43 Sekunden. Freiwillige Reparatur, 10 Sekunden.")
    assert eng.answer_damage([("repair_opt", None)], 0, 0).endswith("Wie lange die Reparatur dauert, weiß ich erst in der Box.")
    assert english.answer_damage([], 0, 0) == "No damage reported."
    after = {"driver": "Tim Muster", "me": False, "swap": True, "state": "next"}
    plan = {"rows": [after], "next_in": 1200.0}
    assert eng.answer_stint(plan) == "Noch 20 Minuten, dann Fahrerwechsel auf Tim."
    assert eng.answer_stint({**plan, "rows": [{**after, "me": True}]}) == "Noch 20 Minuten, dann du übernimmst."
    assert eng.answer_stint({**plan, "rows": [{**after, "swap": False}]}) == "Noch 20 Minuten, dann Boxenstopp."
    assert eng.answer_stint({"rows": [], "next_in": None}) == "Es kommt kein Wechsel mehr."


def test_own_sentences_go_first_and_common_words_only_count_alone():
    own = {"weather": ["wie ist es"], "damage": ["karre"], "fuel": ["wer ist hinter mir"]}
    assert understand("Wie ist es?", "de", own).intents == ("weather",)
    assert understand("Wie ist es denn", "de", own).intents == ("weather",)  # Füllwörter zählen nicht
    assert understand("Wie ist es mit dem Sprit?", "de", own).intents == ("fuel",)
    assert understand("Sag mal was über die Karre", "de", own).intents == ("damage",)
    assert understand("Wer ist hinter mir?", "de", own).intents == ("fuel",)  # so gelernt
    assert understand("Wer ist hinter mir", "de").intents == ("behind",)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_sentences_of_the_voice_test_are_understood(lang):
    from myraceengineer.phrasebook import SENTENCES

    for intent, text in SENTENCES[lang]:
        heard = understand(text, lang)
        assert (heard.kind, heard.intents) == ("sure", (intent,)), text


def test_start_answer_follows_the_session():
    def ask(planned=None, lang="de", **raw):
        return session(lang)[0].engineer.answer_start({"session_type": "Race", **raw}, planned)

    assert ask(state=1, grid_remain=42.4, standing_start=True) == "Noch 42 Sekunden bis zum Start."
    assert ask(state=1, grid_remain=42.4, standing_start=False) == "Noch 42 Sekunden bis zur Einführungsrunde."
    assert ask(state=1, grid_remain=180.0) == "Das Rennen startet in etwa 3 Minuten."
    assert ask(state=1, grid_remain=None).startswith("Es geht bald los.")
    assert ask(state=2) == ask(state=3) == ask(state=1, grid_remain=0.4) == "Es geht jeden Moment los."
    assert ask(state=4) == "Das Rennen läuft schon." and ask(state=5) == ask(state=6) == "Das Rennen ist schon vorbei."
    practice = {"session_type": "Practice", "state": 4}
    assert ask(**practice, until_race=740.0, planned=(20, 0)) == "Das Rennen startet in etwa 12 Minuten."
    assert ask(**practice, until_race=20.0) == "Das Rennen startet in etwa einer Minute."
    assert ask(**practice, planned=(20, 5)) == "Laut Stintplan ist der Start für 20 Uhr 5 geplant."
    assert ask(**practice, planned=(1, 0)) == "Laut Stintplan ist der Start für ein Uhr geplant."
    assert ask(**practice, planned=(20, 5), lang="en").endswith("at 20:05.") and ask(**practice).endswith("weiß ich noch nicht.")


def test_time_until_the_race_adds_the_sessions_between():
    from myraceengineer.watchers.start import until_race

    weekend = [{"type": "Practice", "seconds": 600.0}, {"type": "Lone Qualify", "seconds": 480.0}, {"type": "Race", "seconds": None}]
    assert until_race(weekend, 0, 100.0) == 580.0 and until_race(weekend, 1, 100.0) == 100.0
    assert until_race(weekend, 2, 100.0) is None and until_race(weekend[:2], 0, 100.0) is None and until_race(weekend, None, 1.0) is None
    assert until_race(weekend, 0, None) is None and until_race([weekend[0], {"type": "Warmup", "seconds": None}, weekend[2]], 0, 5.0) is None


def test_start_is_answered_from_the_running_session():
    live, _ = session()
    assert live.on_spoken("Wann startet das Rennen?")[1].endswith("weiß ich noch nicht.")
    live.update_stints({"session_type": "Practice", "state": 4, "time": 5.0, "until_race": 300.0}, driving=True)
    assert live.on_spoken("Wann startet das Rennen?")[1] == "Das Rennen startet in etwa 5 Minuten."
    live.race = True
    live.update_stints({"session_type": "Race", "state": 1, "time": 5.0, "grid_remain": 30.0}, driving=False)
    assert live.on_spoken("Wann geht es los?")[1] == "Noch 30 Sekunden bis zum Start."


def test_small_talk():
    live, _ = session()
    assert live.on_spoken("Was hast du gegessen?")[1] == "Currywurst mit Pommes, aber ist jetzt irrelevant."
    assert live.on_spoken("Was ist die Antwort auf alles?")[1] == "42"
    assert understand("Was hast du gesagt?", "de").intents == ("repeat",)


def test_engineer_says_his_configured_name():
    live, _ = session()
    assert live.on_spoken("Wie heißt du?")[1] == "Ich bin Thorsten."
    live.engineer.configure(engineer_name="Anna-Lena")
    assert live.on_spoken("Wie heißt du?")[1] == "Ich bin Anna-Lena."
    live.engineer.configure(engineer_name="")
    assert live.on_spoken("Wie heißt du?")[1] == "Ich bin dein Renningenieur."


def test_broken_car_wins_over_a_misheard_accident():
    """So kam „Ist bei meinem Unfall etwas kaputt gegangen?“ im Personentest an."""
    heard = understand("ist beim vorfälle etwas kaputt gegangen", "de")
    assert (heard.kind, heard.intents) == ("sure", ("damage",))
    assert understand("wie viele vorfälle haben wir", "de").intents == ("incidents",) and understand("was ist das", "de").kind == "unknown"


@pytest.mark.parametrize("heard", ["wie stark ist das vorfälle feedback", "wie stark ist das vorn feedback", "vorfälle feedback", "wie stark ist das vorige feedback"])
def test_misheard_force_feedback(heard):
    """So versteht die Erkennung „Force Feedback“ in etwa jedem dritten Fall."""
    found = understand(heard, "de")
    assert (found.kind, found.intents) == ("sure", ("ffb",))


FRIENDS = [{"nickname": "", "iracing_name": "Max Beispiel", "iracing_id": 7}, {"nickname": "Speedy", "iracing_name": "Tom Muster", "iracing_id": 8},
           {"nickname": "", "iracing_name": "Eva Probe", "iracing_id": 9}]


@pytest.mark.parametrize("lang, text, who", [
    ("de", "Wo liegt Max?", "Max"), ("de", "Auf welchem Platz ist Max denn?", "Max"), ("de", "Position Speedy", "Speedy"), ("de", "Wo ist Tom?", "Speedy"),
    ("en", "What position is Max in?", "Max"), ("en", "Where is Eva?", "Eva"),
    ("de", "Auf welchem Platz bin ich?", ""), ("de", "Max", ""), ("de", "Wo liegt Paul?", ""), ("de", "Mag Max Kaffee?", ""), ("de", "was max du am boxen ende", "")])
def test_asks_for_a_friend(lang, text, who):
    heard = understand(text, lang, None, call_names(FRIENDS))
    assert heard.who == who and (heard.intents == ("friend",)) == bool(who)


@pytest.mark.parametrize("lang, topic, texts", [
    ("de", "friend_gap", ["Wie weit ist Max weg?", "Abstand zu Max", "Wie weit ist Max vor mir?"]), ("de", "friend_lap", ["Wie schnell war Max?", "Welche Zeit fährt Max?", "Bestzeit von Max"]),
    ("de", "friend_pit", ["Ist Max an der Box?", "War Max schon in der Box?"]), ("en", "friend_gap", ["How far away is Max?", "Gap to Max"]),
    ("en", "friend_lap", ["How fast was Max?", "What was the last lap of Max?"]), ("en", "friend_pit", ["Is Max in the pits?"])])
def test_asks_more_about_a_friend(lang, topic, texts):
    for text in texts:
        heard = understand(text, lang, None, call_names(FRIENDS))
        assert (heard.intents, heard.who) == ((topic,), "Max"), text


def test_gap_lap_and_pit_of_a_friend():
    live, _ = session()
    live.known_friends = FRIENDS
    ask = lambda text: live.on_spoken(text)[1]  # noqa: E731
    row = lambda i, uid, name, best: {"idx": i, "user_id": uid, "name": name, "me": i == 0, "same_class": True, "best": best}  # noqa: E731
    live.rivals.set_drivers([row(0, 1, "Ich", 90.0), row(1, 7, "Max Beispiel", 89.6), row(2, 8, "Tom Muster", None)])
    live.race = False
    assert ask("Wie weit ist Max weg?") == "Die Bestzeit von Max ist 4 Zehntel schneller als deine." and ask("Wie weit ist Speedy weg?") == "Speedy hat noch keine Zeit."
    assert ask("Wie schnell war Max?") == "Die Bestzeit von Max ist 1 Minute 29,6." and ask("Ist Max an der Box?") == "Max ist gerade nicht auf der Strecke."
    live.race, live._gap_lap_time = True, lambda: 100.0
    car = lambda i, pct, **more: CarState(i, str(i), "x", 3, pct, **more)  # noqa: E731
    live.update_cars([car(0, 0.5), car(1, 0.52, last_lap=91.0), car(2, 0.4, on_pit_road=True)], 0)
    assert ask("Wie weit ist Max weg?") == "Max ist 2 Sekunden vor dir." and ask("Wie schnell war Max?") == "Max fuhr zuletzt 1 Minute 31,0. Bestzeit 1 Minute 29,6."
    assert ask("Ist Max an der Box?") == "Max ist auf der Strecke." and ask("Wie weit ist Speedy weg?") == ask("Ist Speedy an der Box?") == "Speedy ist an der Box."
    live.update_cars([car(0, 0.5), CarState(1, "1", "x", 1, 0.2)], 0)
    assert ask("Abstand zu Max") == "Max ist mindestens eine Runde hinter dir."
    live.rivals.set_drivers([row(0, 7, "Max Beispiel", 90.0)])  # Teamkollege fährt
    assert ask("Wie weit ist Max weg?") == "Max sitzt gerade in deinem Auto."


def test_shared_first_names_need_a_nickname():
    twins = [{"nickname": "Speedy", "iracing_name": "Max Muster"}, {"nickname": "Blitz", "iracing_name": "Max Probe"}, {"nickname": "", "iracing_name": ""}]
    assert call_names(twins) == {"Speedy": ("Speedy",), "Blitz": ("Blitz",)}


def test_place_of_a_friend_in_race_and_practice():
    live, said = session()
    live.known_friends = FRIENDS
    ask = lambda text: live.on_spoken(text)[1]  # noqa: E731
    assert ask("Wo liegt Max?") == "Max ist nicht in dieser Session."
    drivers = [{"idx": i, "user_id": uid, "name": name, "me": i == 0, "same_class": i != 3, "best": best}
               for i, uid, name, best in ((0, 1, "Ich", 90.0), (1, 7, "Max Beispiel", 89.0), (2, 8, "Tom Muster", None), (3, 9, "Eva Probe", 80.0))]
    live.rivals.set_drivers(drivers)
    live.race = False
    assert ask("Wo liegt Max?") == "Max liegt auf Platz 1." and ask("Wo liegt Speedy?") == "Speedy hat noch keinen Platz." == said[-1]
    live.race = True
    cars = [CarState(i, str(i), "x", 3, 0.5, position=9, class_position=p) for i, p in ((0, 4), (1, 6), (3, 2))]
    live.update_cars(cars, 0)
    live.update_cars(cars[:1], 0)  # Max ist ausgestiegen, sein Platz bleibt bekannt
    assert ask("Wo liegt Max?") == "Max liegt auf Platz 6." and ask("Wo ist Eva?") == "Eva liegt in einer anderen Klasse auf Platz 2."
    live.race = False
    live.update_cars(cars, 0)
    assert ask("Wo liegt Max?") == "Max liegt auf Platz 1."
