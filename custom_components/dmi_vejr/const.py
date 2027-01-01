DOMAIN = "dmi_vejr"
NAME = "DMI Vejr"
NATIONAL_ID = "denmark"
METEOALARM_UPDATE_MINUTES = 5
SOURCE_NAMES = {
    "da": {
        "sensor": "sensor", "station": "lokal", "forecast": "prognose",
        "calculated": "beregnet", "measured": "målt"
    },
    "en": {
        "sensor": "sensor", "station": "local", "forecast": "forecast",
        "calculated": "calculated", "measured": "measured"
    }
}

def source_name(hass, source):
    language = "da" if hass.config.language == "da" else "en"
    return SOURCE_NAMES[language][source]