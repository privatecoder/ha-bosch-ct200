"""Operating and fault codes of the Bosch Condens 6000 W (cause code / display code).

Source: Bosch Condens 6000 W installation manual 6 721 836 887 (2021/07),
troubleshooting section (status overview and the lock-out and blocking fault
tables). Short descriptions in own words.

``category`` is a static classification from the manual, not the boiler's current
state:

- operation: normal operating state, sequence or test
- locking: listed in the lock-out fault table (224, 227, 240 and 241 are also in
  the blocking table; whether the boiler retries first depends on the fault)
- blocking: listed only in the blocking fault table
- warning: remaining conditions listed in neither fault table

``display`` is the display code the manual lists for the cause code; None where the
manual lists none or is ambiguous (213, 237). The boiler's actual display shows in
the display code sensor.
"""
from __future__ import annotations

from typing import NamedTuple


class StatusCode(NamedTuple):
    """One cause code."""

    display: str | None
    category: str
    en: str
    de: str


STATUS_CODES: dict[int, StatusCode] = {
    200: StatusCode(None, "operation", "Heating active", "Heizbetrieb"),
    201: StatusCode(None, "operation", "Hot water active", "Warmwasserbetrieb"),
    202: StatusCode(None, "operation", "Anti-cycle delay active", "Taktsperre aktiv"),
    203: StatusCode(None, "operation", "Standby", "Bereitschaft"),
    204: StatusCode(None, "operation", "Standby, boiler temperature above setpoint", "Bereitschaft, Kesseltemperatur über Sollwert"),
    205: StatusCode(None, "operation", "Waiting for air flow", "Wartet auf Luftdurchsatz"),
    207: StatusCode("CE", "warning", "System pressure too low", "Anlagendruck zu niedrig"),
    208: StatusCode(None, "operation", "Flue gas test mode active", "Abgasmessbetrieb aktiv"),
    210: StatusCode("E9", "warning", "Flue gas thermostat or air pressure switch tripped", "Abgasthermostat oder Luftdruckwächter ausgelöst"),
    211: StatusCode(None, "warning", "TTB safety contact open", "TTB-Schutzkontakt offen"),
    212: StatusCode(None, "blocking", "Safety temperature rising too fast", "Sicherheitstemperatur steigt zu schnell"),
    213: StatusCode(None, "blocking", "Temperature difference too large (supply/safety or supply/return)", "Temperaturdifferenz zu groß (Vorlauf/Sicherheit oder Vorlauf/Rücklauf)"),
    214: StatusCode("C7", "locking", "Fan not running", "Gebläse läuft nicht"),
    215: StatusCode("C6", "locking", "Fan too fast", "Gebläse zu schnell"),
    216: StatusCode("C6", "locking", "Fan too slow", "Gebläse zu langsam"),
    217: StatusCode("C7", "locking", "No air flow after start", "Kein Luftdurchsatz nach Start"),
    218: StatusCode("E5", "locking", "Supply temperature too high", "Vorlauftemperatur zu hoch"),
    219: StatusCode("E9", "locking", "Safety sensor temperature too high", "Sicherheitsfühler zu heiß"),
    220: StatusCode("E9", "locking", "Safety sensor short circuit", "Sicherheitsfühler Kurzschluss"),
    221: StatusCode("E9", "locking", "Safety sensor open circuit", "Sicherheitsfühler Unterbrechung"),
    222: StatusCode("E2", "locking", "Supply sensor short circuit", "Vorlauffühler Kurzschluss"),
    223: StatusCode("E2", "locking", "Supply sensor open circuit", "Vorlauffühler Unterbrechung"),
    224: StatusCode("E9", "locking", "High-limit thermostat tripped", "Maximalthermostat ausgelöst"),
    225: StatusCode(None, "warning", "Supply/safety temperature difference above limit", "Differenz Vorlauf/Sicherheitsfühler über Grenzwert"),
    227: StatusCode("EA", "locking", "No flame signal after ignition", "Nach Zündung kein Flammensignal"),
    228: StatusCode("F7", "locking", "Flame signal before burner start", "Flammensignal vor Brennerstart"),
    229: StatusCode("EA", "locking", "Flame signal lost during operation", "Flammensignal im Betrieb verloren"),
    230: StatusCode("EA", "warning", "Flame signal out of range", "Flammensignal außerhalb des Bereichs"),
    231: StatusCode("FD", "locking", "Mains supply fault", "Netzspannungsfehler"),
    232: StatusCode("D3", "warning", "External shut-off contact open", "Externer Abschaltkontakt offen"),
    233: StatusCode("9U", "locking", "Coding plug (HCM) fault, e.g. plug problem", "Fehler Kodierstecker (HCM), z. B. Steckerproblem"),
    234: StatusCode("EA", "locking", "Gas valve coil disconnected", "Gasventilspule nicht angeschlossen"),
    237: StatusCode(None, "locking", "Air flow for 24 h with fan running continuously, or internal fault", "Luftdurchsatz seit 24 h mit Gebläse im Dauerlauf oder interner Fehler"),
    238: StatusCode("F0", "locking", "Internal fault, replace control unit", "Interner Fehler, Bedieneinheit tauschen"),
    239: StatusCode("F0", "locking", "Relay fault", "Relaisfehler"),
    240: StatusCode("D1", "locking", "Return sensor short circuit", "Rücklauffühler Kurzschluss"),
    241: StatusCode("D1", "locking", "Return sensor open circuit", "Rücklauffühler Unterbrechung"),
    242: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    243: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    244: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    245: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    246: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    247: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    248: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    249: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    250: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    251: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    252: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    253: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    254: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    255: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    256: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    257: StatusCode("B7", "locking", "Internal fault, replace control unit", "Interner Fehler, Bedieneinheit tauschen"),
    258: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    259: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    260: StatusCode(None, "blocking", "No temperature rise after burner start", "Kein Temperaturanstieg nach Brennerstart"),
    261: StatusCode("EA", "locking", "Ignition timing fault", "Fehler Zündzeit"),
    262: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    263: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    264: StatusCode("C1", "blocking", "Air flow stopped during operation", "Luftdurchsatz im Betrieb abgebrochen"),
    265: StatusCode(None, "warning", "Forced standby, energy transfer limit", "Erzwungene Bereitschaft, Leistungsgrenze"),
    266: StatusCode("CE", "warning", "No pressure change detected after pump start", "Nach Pumpenstart keine Druckänderung erkannt"),
    267: StatusCode("F0", "locking", "Response time fault", "Fehler Antwortzeit"),
    268: StatusCode(None, "operation", "Component test mode active", "Komponententestmodus aktiv"),
    269: StatusCode("EA", "warning", "Igniter active too long", "Zündung zu lange aktiv"),
    270: StatusCode(None, "operation", "Ignition in progress", "Zündung läuft"),
    271: StatusCode("D4", "blocking", "Supply/safety temperature difference too high", "Differenz Vorlauf/Sicherheitsfühler zu hoch"),
    272: StatusCode("F0", "locking", "Internal fault", "Interner Fehler"),
    273: StatusCode("C4", "blocking", "Air flow registered over the past 24 h", "Luftdurchsatz über die letzten 24 h registriert"),
    274: StatusCode(None, "operation", "Flame signal detected within 24 h", "Flammensignal innerhalb von 24 h erkannt"),
    276: StatusCode("E9", "blocking", "Supply temperature above 95 °C", "Vorlauftemperatur über 95 °C"),
    277: StatusCode("E9", "blocking", "Safety sensor above 95 °C", "Sicherheitsfühler über 95 °C"),
    278: StatusCode("F0", "locking", "Sensor self-test failed", "Fühler-Selbsttest fehlgeschlagen"),
    279: StatusCode("F0", "locking", "Internal fault or supply problem (unstable reading)", "Interner Fehler oder Versorgungsproblem (instabiler Messwert)"),
    280: StatusCode("F0", "locking", "Post-purge timing fault", "Fehler Nachlaufzeit"),
    281: StatusCode("A1", "blocking", "Pump blocked or air in pump", "Pumpe blockiert oder Luft in der Pumpe"),
    282: StatusCode("H5", "warning", "No pump feedback", "Keine Rückmeldung der Pumpe"),
    283: StatusCode(None, "operation", "Burner starting", "Brenner startet"),
    284: StatusCode(None, "operation", "Gas valve open, first safety time running", "Gasventil offen, erste Sicherheitszeit läuft"),
    285: StatusCode("E9", "blocking", "Return temperature above 95 °C", "Rücklauftemperatur über 95 °C"),
    286: StatusCode("D1", "locking", "Return temperature too high", "Rücklauftemperatur zu hoch"),
    287: StatusCode("F0", "warning", "Ionisation electrode short circuit", "Ionisationselektrode Kurzschluss"),
    288: StatusCode("CF", "warning", "Pressure switch not connected or shorted to phase", "Druckschalter nicht angeschlossen oder Schluss gegen Phase"),
    289: StatusCode("CF", "warning", "Pressure switch not connected or shorted to earth", "Druckschalter nicht angeschlossen oder Schluss gegen Erde"),
    290: StatusCode("F0", "locking", "Internal fault or supply fault", "Interner Fehler oder Versorgungsfehler"),
    305: StatusCode(None, "operation", "Anti-cycle delay active (hot water)", "Taktsperre aktiv (Warmwasser)"),
    306: StatusCode("FA", "locking", "Flame signal after burner stop", "Flammensignal nach Brennerstopp"),
    307: StatusCode(None, "warning", "Pump seized", "Pumpe festgesetzt"),
    308: StatusCode(None, "warning", "Pump running with air", "Pumpe läuft mit Luft"),
    309: StatusCode(None, "operation", "Heating and hot water active", "Heiz- und Warmwasserbetrieb"),
    310: StatusCode(None, "warning", "Communication fault (CUS)", "Kommunikationsfehler (CUS)"),
    311: StatusCode(None, "warning", "CUS blocked", "CUS blockiert"),
    312: StatusCode(None, "warning", "CUS blocked", "CUS blockiert"),
    313: StatusCode(None, "warning", "Faulty CUS state reported", "Fehlerhafter CUS-Zustand gemeldet"),
    314: StatusCode(None, "warning", "Main system switched off during super-blocking", "Hauptsystem während Superblockierung abgeschaltet"),
    315: StatusCode(None, "warning", "Repeated lack of water flow", "Wiederholt zu wenig Wasserdurchfluss"),
    316: StatusCode("E9", "warning", "Flue gas sensor too hot", "Abgasfühler zu heiß"),
    317: StatusCode("A3", "warning", "Flue gas sensor short circuit", "Abgasfühler Kurzschluss"),
    318: StatusCode("E9", "warning", "Flue gas sensor open circuit", "Abgasfühler Unterbrechung"),
    321: StatusCode(None, "operation", "Flue gas monitoring self-test running", "Selbsttest Abgasüberwachung läuft"),
    322: StatusCode(None, "warning", "Internal fault", "Interner Fehler"),
    323: StatusCode("A8", "warning", "EMS bus communication fault", "Kommunikationsfehler EMS-Bus"),
    324: StatusCode(None, "warning", "Hot water sensor faulty", "Warmwasserfühler defekt"),
    325: StatusCode(None, "warning", "Hot water sensor installed incorrectly", "Warmwasserfühler falsch montiert"),
    326: StatusCode(None, "warning", "Storage tank sensor faulty", "Speicherfühler defekt"),
    327: StatusCode(None, "warning", "Reset button stuck or shorted", "Reset-Taste klemmt oder kurzgeschlossen"),
    328: StatusCode("F7", "locking", "Internal fault", "Interner Fehler"),
    329: StatusCode("CE", "warning", "No pressure change detected after pump start", "Nach Pumpenstart keine Druckänderung erkannt"),
    332: StatusCode("E5", "locking", "Supply sensor above 110 °C", "Vorlauffühler über 110 °C"),
    333: StatusCode(None, "warning", "Start temporarily blocked (heating flow fault)", "Start vorübergehend gesperrt (Heizungsdurchfluss)"),
    338: StatusCode("F0", "locking", "Too many short starts without flow confirmation", "Zu viele Kurzstarts ohne Durchflussbestätigung"),
    341: StatusCode("D4", "warning", "Heating: supply/return rising too fast", "Heizung: Vor-/Rücklauf steigt zu schnell"),
    342: StatusCode("D4", "warning", "Hot water: supply rising too fast", "Warmwasser: Vorlauf steigt zu schnell"),
    343: StatusCode("ED", "warning", "Heating: flue gas rising, supply not", "Heizung: Abgas steigt, Vorlauf nicht"),
    344: StatusCode("ED", "warning", "Hot water: flue gas rising, supply not", "Warmwasser: Abgas steigt, Vorlauf nicht"),
    345: StatusCode("EF", "warning", "Supply/return unchanged after start", "Vor-/Rücklauf nach Start unverändert"),
    346: StatusCode("EC", "warning", "Flue gas temperature rising too fast", "Abgastemperatur steigt zu schnell"),
    347: StatusCode("E3", "warning", "Return warmer than supply after start", "Rücklauf nach Start wärmer als Vorlauf"),
    348: StatusCode("EE", "warning", "Hot water supply temperature too high", "Warmwasser-Vorlauftemperatur zu hoch"),
    349: StatusCode("EF", "blocking", "Heating: boiling detected (supply/return spread above 18 K at minimum output)", "Heizung: Siedeerkennung (Spreizung über 18 K bei Mindestleistung)"),
    350: StatusCode("E2", "warning", "Supply sensor short circuit", "Vorlauffühler Kurzschluss"),
    351: StatusCode("E2", "warning", "Supply sensor disconnected", "Vorlauffühler getrennt"),
    353: StatusCode(None, "warning", "Burner temporarily inhibited (20-minute shutdown criterion in the past 24 h)", "Brenner vorübergehend gesperrt (20-min-Abschaltkriterium innerhalb von 24 h)"),
    354: StatusCode(None, "warning", "Overpressure setting cleared", "Überdruck-Einstellung gelöscht"),
    357: StatusCode(None, "operation", "Heat exchanger venting programme active", "Entlüftungsprogramm Wärmetauscher aktiv"),
    358: StatusCode(None, "operation", "Three-way valve operated", "3-Wege-Ventil betätigt"),
    359: StatusCode(None, "warning", "Hot water outlet temperature too high", "Warmwasser-Austrittstemperatur zu hoch"),
    362: StatusCode("9A", "locking", "Coding plug (HCM) fault, e.g. module not seated correctly", "Fehler Kodierstecker (HCM), z. B. Modul falsch montiert"),
    364: StatusCode("FA", "locking", "Gas valve EV2 tightness test failed", "Dichtheitsprüfung Gasventil EV2 fehlgeschlagen"),
    365: StatusCode("FB", "locking", "Gas valve EV1 tightness test failed", "Dichtheitsprüfung Gasventil EV1 fehlgeschlagen"),
    372: StatusCode(None, "warning", "Heat request ignored temporarily (component protection)", "Wärmeanforderung vorübergehend ignoriert (Bauteilschutz)"),
    373: StatusCode("8C", "warning", "Super-blocking after repeated overheating (high-limit thermostat)", "Superblockierung nach wiederholter Übertemperatur (Maximalthermostat)"),
    374: StatusCode("8C", "warning", "Super-blocking after repeated flame signal loss during operation", "Superblockierung nach wiederholtem Flammensignalverlust im Betrieb"),
    375: StatusCode("E4", "warning", "Hot water inlet sensor short circuit", "Warmwasser-Eintrittsfühler Kurzschluss"),
    376: StatusCode("E4", "warning", "Hot water inlet sensor open circuit", "Warmwasser-Eintrittsfühler Unterbrechung"),
    380: StatusCode(None, "blocking", "Hot water inlet warmer than outlet", "Warmwasser-Eintritt wärmer als Austritt"),
    800: StatusCode("CC", "warning", "Outdoor sensor faulty", "Außenfühler defekt"),
    808: StatusCode("A7", "warning", "Hot water sensor faulty", "Warmwasserfühler defekt"),
    810: StatusCode(None, "warning", "Hot water stays cold", "Warmwasser bleibt kalt"),
    828: StatusCode(None, "warning", "Pressure switch faulty", "Druckschalter defekt"),
}


def describe(code: int | None, language: str | None = None) -> str | None:
    """Description of a cause code in German or English (other languages)."""
    entry = STATUS_CODES.get(code) if code is not None else None
    if entry is None:
        return None
    german = isinstance(language, str) and language.lower().startswith("de")
    return entry.de if german else entry.en
