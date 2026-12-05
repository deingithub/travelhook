"this module, or rather its function format_travelynx, renders nice embed describing the current journey"

from itertools import groupby
import json
from datetime import datetime, timedelta
import random
import re
import urllib

import discord
import tomli
from haversine import haversine

from . import database as DB
from .helpers import (
    config,
    format_delta,
    format_time,
    generate_train_link,
    LineEmoji,
    trip_length,
    random_id,
    replace_city_suffix_with_prefix,
    decline_operator_with_article,
    zugid,
    format_timezone,
)

re_remove_vienna_suffixes = re.compile(r"(?P<name>Wien .+) \(.+\)")
re_hbf = re.compile(r"(?P<city>.+) Hbf")
re_hauptbahnhof = re.compile(
    r"Hauptbahnhof(?: \(S?\+?U?\)| \(Tram\/Bus\))?, (?P<city>.+)"
)
re_station_city = re.compile(
    r"((S-)?Bahnhof |(S-)?Bh?f\.? )?(?P<station>.+), (?P<city>.+)"
)
re_u_number = re.compile(r"(?P<station>.+) [\(\[]U\d+[\)\]]")
re_decompose_him = re.compile(r"(?P<from>.+) - (?P<to>.+): Information\. (?P<msg>.+)")

blanket_replace_train_type = {
    "Ersatzverkehr": "SEV",
    "EV": "SEV",
    "ExpressBus": "Bus",
    "FERRY": "boat",
    "IRE": "RE",
    "RNV": "STR",
    "MetroBus": "Bus",
    "Niederflurbus": "Bus",
    "Niederflurstrab": "STR",
    "O-Bus": "Bus",
    "RegionalBus": "Bus",
    "Schiff": "boat",
    "Stadtbahn": "STB",
    "Stadtbus": "Bus",
    "StadtBus": "Bus",
    "Strab": "STR",
    "Straßenbahn": "STR",
    "SKW": "S",
    "SVG": "FEX",
    "Tram": "STR",
    "TRAM": "STR",
    "Trm": "STR",
    "west": "WB",
}
london_overground_lines = {
    "Lioness",
    "Mildmay",
    "Windrush",
    "Weaver",
    "Suffragette",
    "Liberty",
}
london_underground_lines = {
    "Bakerloo",
    "Central",
    "Circle",
    "District",
    "Hammersmith & City",
    "Jubilee",
    "Metropolitan",
    "Northern",
    "Piccadilly",
    "Victoria",
    "Waterloo & City",
    "Elizabeth line",
}
british_tocs = {
    "Avanti",
    "c2c",
    "Caledonian Sleeper",
    "Chiltern Railways",
    "CrossCountry",
    "East Midlands Railway",
    "Gatwick Express",
    "Grand Central",
    "Great Northern",
    "Great Western Railway",
    "Greater Anglia",
    "Heathrow Express",
    "Hull Trains",
    "Merseyrail",
    "Northern",
    "TransPennine Express",
    "Thameslink",
    "LNR",
    "LNER",
    "lumo",
    "ScotRail",
    "Southeastern",
    "Southern",
    "Stansted Express",
    "Transport for Wales Rail",
    "London Overground",
    "London Docklands Light Railway - TfL",
    "London Underground (TfL)",
}
train_types_config = {}
with open("train_types.toml", "rb") as f:
    train_types_config = tomli.load(f)

emoji_cache = {}


def get_network(status):
    if "network" in status:
        return status["network"]

    hafas_data = DB.DB.execute(
        "SELECT hafas_data FROM trips WHERE journey_id = ? AND hafas_data != '{}'",
        (zugid(status),),
    ).fetchone()
    if hafas_data:
        hafas_data = json.loads(hafas_data["hafas_data"])
    else:
        hafas_data = {}

    operator = status.get("operator", hafas_data.get("operator")) or ""

    lat = status["fromStation"]["latitude"]
    lon = status["fromStation"]["longitude"]

    # network NS: Nederlandse Spoorwegen trains
    if operator == "Nederlandse Spoorwegen":
        return "NS"

    # network KVV: Stadtbahn Karlsruhe
    if operator in (
        "Albtal-Verkehrs-Gesellschaft mbH",
        "Albtal-Verkehrs-Gesellschaft",
        "Tram VBK",
        "Verkehrsbetriebe Karlsruhe GmbH",
    ) or (
        status["train"]["type"] in ("STR", "TRAM")
        and haversine((lat, lon), (49.009, 8.417)) < 15
    ):
        return "KVV"

    # network RNV: trams in mannheim, ludwigshafen and heidelberg
    if (
        operator.startswith("Rhein-Neckar-Verkehr")
        or operator.startswith("RNV")
        or (
            (status["train"]["type"] in ("", "STB", "Stadtbahn", "Straßenbahn", "STR", "RNV", "TRAM"))
            and haversine((lat, lon), (49.47884, 8.55787)) < 29
        )
    ):
        return "RNV"

    # network WL: U-Bahn Wien
    if operator.startswith("Wiener Linien"):
        return "WL"

    if "Tokyo Metro" in operator or "Toei Subway" in operator:
        return "Tokyo"

    if "regiobahn" in operator.casefold():
        return "REGIOBAHN"

    # network SWien: S-Bahn Wien
    if haversine((lat, lon), (48.21, 16.39)) < 70:
        return "SWien"

    # network AT: austrian trains
    if (
        8100000 < status["fromStation"]["uic"] < 8200000
        or 8100000 < status["toStation"]["uic"] < 8200000
    ):
        return "AT"

    # network DPP: Praha metro
    if haversine((lat, lon), (50.08, 14.42)) < 12:
        return "DPP"

    # network BKV: Budapest metro
    if haversine((lat, lon), (47.49, 19.04)) < 10:
        return "BKV"

    # network Ü: Stadtbahn Hannover
    if (
        status["train"]["type"].casefold().strip() in ("str", "stb", "stadtbahn")
        and haversine((lat, lon), (52.369, 9.740)) < 20
    ):
        return "Ü"

    # network KVB: Stadtbahn Köln/Bonn
    if (50.62 < lat < 51.04) and (6.72 < lon < 7.26):
        return "KVB"

    # network BVG: U-Bahn Berlin
    if haversine((lat, lon), (52.52, 13.41)) < 30:
        return "BVG"

    # network HHA: U-Bahn Hamburg
    if haversine((lat, lon), (53.54, 10.01)) < 30:
        return "HHA"

    # network MVG: U-Bahn München
    if haversine((lat, lon), (48.15, 11.54)) < 30:
        return "MVG"

    # network NRW: Stadtbahn Rhein/Ruhr
    if (51.06 < lat < 51.68) and (6.46 < lon < 7.77):
        return "NRW"

    # network VAG: U-Bahn Nürnberg
    if haversine((lat, lon), (49.45, 11.05)) < 10:
        return "VAG"

    # network VGF: Stadtbahn Frankfurt
    if haversine((lat, lon), (50.11, 8.68)) < 30:
        return "VGF"

    # network SAAR: Saarbahn
    if haversine((lat, lon), (49.25, 6.98)) < 19 and status["train"]["type"] in (
        "STR",
        "STB",
    ):
        return "SAAR"

    # network ST: third-party operators in the netherlands
    if operator in ("Blauwnet", "Arriva Nederland", "RRReis", "R-net"):
        return "ST"

    if operator in (
        "Schweizerische Bundesbahnen",
        "Schweizerische Bundesbahnen SBB",
        "Schweizerische Südostbahn (sob)",
        "BLS AG",
        "BLS AG (bls)",
    ):
        return "CH-FV"

    if operator in (
        "Transport publics de la Région Lausannoise",
        "Transports Publics de la Région Lausannoise sa",
    ) or (
        haversine((lat, lon), (46.52, 6.63)) < 6
        and status["train"]["type"] in ("U", "M")
    ):
        return "tl"

    if operator == "CTS":
        return "CTS"

    trainplusline = (
        f"{status['train']['type']} {status['train']['line']}".removeprefix("SUBWAY")
        .removeprefix("METRO")
        .strip()
    )
    if (
        (700000 < (status["fromStation"]["uic"] or 0) < 710000)
        or trainplusline in london_overground_lines
        or trainplusline in london_underground_lines
        or trainplusline in british_tocs
        or operator in british_tocs
        or trainplusline in ("STR DLR", "DLR")
        and not status["backend"]["name"] == "KVV"
    ):
        return "UK"

    return ""


def get_display(bot, status):
    ret = {}
    all_types = [
        t.get("type").casefold()
        for t in train_types_config["train_types"]
        if "type" in t
    ]
    for type in status["train"]["type"].strip().split("|"):
        line = status["train"]["line"]

        type = blanket_replace_train_type.get(type, type)

        if get_network(status) == "DPP":
            if line in ("A", "B", "C"):
                type = "U"

        if get_network(status) == "BKV":
            if not type and line in ("M1", "M2", "M3", "M4"):
                type = "M"
                line = line[1:]

        if get_network(status) == "UK":
            trainplusline = (
                f"{status['train']['type']} {status['train']['line']}".removeprefix(
                    "SUBWAY"
                )
                .removeprefix("METRO")
                .strip()
            )
            if trainplusline in london_overground_lines:
                type = "Overground"
                line = trainplusline
            elif trainplusline in london_underground_lines:
                type = "Underground"
                line = trainplusline
            elif trainplusline == "DLR":
                type = "STR"
                line = "DLR"
            else:
                type = "NationalRail"
        
        if type == "RT":
            type = "STR"
            if not line.startswith("RT"):
                line = f"RT{line}"

        # account for "ME RE2" instead of "RE 2"
        if line and (type.casefold() not in all_types or not type):
            for atype in reversed(sorted(all_types, key=lambda s: len(s))):
                if line.casefold().startswith(atype):
                    type = line[: len(atype)]
                    line = line[len(atype) :]
                    break

        if not type and line == "BB":
            type = "WLB"
            line = ""
        if type == "RT":
            type = "STR"
            line = "RT" + line
        if type == "Bus" and get_network(status) == "WL":
            line = line.replace("A", "ᴀ").replace("B", "ʙ")
        if type == "ICB":
            type = "coach"
            line = "Intercitybus"
        if get_network(status) == "RNV":
            if not type or type in ("Stadtbahn", "Straßenbahn", "TRAM", "STB", "RNV"):
                type = "STR"
            line = line.removeprefix("RNV ")
            if line in ("8X", "9X"):
                line = line.removesuffix("X")

        if status["backend"]["name"] == "BLS":
            bls_replace_train_types = {"B": "Bus", "FUN": "SB", "M": "U", "T": "STR"}
            type = bls_replace_train_types.get(type, type)
            if type == "SN":
                type = "S"
                line = f"N{line}"

        if get_network(status) == "REGIOBAHN" and line.startswith("S"):
            type = "S"

        if status["backend"]["type"] == "MOTIS":
            motis_train_types = {
                "TRAM": "STR",
                "SUBWAY": "M",
                "REGIONAL_RAIL": "",
                "REGIONAL_FAST_RAIL": "",
            }
            type = motis_train_types.get(type, type)

        if get_network(status) == "KVB" and type == "SUBWAY":
            type = "STR"

        # fix "RB RB38", "U U8", … in a lot of regional HAFASes
        if line and line.startswith(type):
            line = line.removeprefix(type)

        for tt in train_types_config["train_types"]:
            # { type = "IC", line = "1",  line_startswith = "1", network = "SBB"}
            if (
                (not "type" in tt or tt["type"].casefold() == type.casefold())
                and (not "line" in tt or tt["line"] == line)
                and (
                    not "line_startswith" in tt
                    or (line and line.startswith(tt["line_startswith"]))
                )
                and (
                    not "network" in tt
                    or tt["network"].casefold() == get_network(status).casefold()
                )
            ):
                if "remove_line_startswith" in tt:
                    line = line.removeprefix(tt["line_startswith"])

                if "fallback" in tt:
                    line = f"{type} {line or ''}".strip()

                # { emoji = "ica,ic1", color = "#ff0404", hide_line_number = true, always_show_train_number = true }
                ret = {
                    "emoji": (ret.get("emoji", "") + " " + emoji(bot, tt)).strip(),
                    "color": tt.get("color", "#2e2e7d"),
                    "type": type,
                    "line": line if not tt.get("hide_line_number") else "",
                    "number": status["train"]["no"],
                    "always_show_train_number": tt.get(
                        "always_show_train_number", False
                    ),
                }
                break

    return ret


def emoji(bot, tt):
    global emoji_cache
    if not emoji_cache:
        for gid in train_types_config["emoji_server_ids"]:
            for emoji in bot.get_guild(gid).emojis:
                emoji_cache[emoji.name] = str(emoji)

    emoji = tt["emoji"].split("|")
    return "".join([emoji_cache.get(e, f"FIXME `{tt}`") for e in emoji])


def merge_names(from_name, to_name):
    "if we have equivalent stations like Hauptbahnhof, X and X Hbf, draw a single line change"

    def try_merge(a, b):
        if a.removesuffix("Hbf") == b.removesuffix("Hauptbahnhof"):
            return a

        if (
            (m := re_hbf.match(a))
            and (m2 := re_hauptbahnhof.match(b))
            and m["city"] == m2["city"]
        ):
            return f"{m['city']} Hbf"

        if (
            (m := re_station_city.match(a))
            and m["station"] == "Bahnhof"
            and m["city"] == b
        ):
            return a

        if (
            (m := re_station_city.match(a))
            and (m2 := re_station_city.match(b))
            and m["city"] == m2["city"]
            and m["station"].removesuffix(" (U)") == m2["station"].removesuffix(" (U)")
        ):
            return f"{m['station'].removesuffix(' (U)')}, {m['city']}"

        if (m := re_station_city.match(a)) and b in (
            f"{m['city']} {m['station']}",
            f"{m['city']}-{m['station']}",
        ):
            return b

        if (m := re_u_number.match(a)) and b == m["station"]:
            return m["station"]

        if (
            (m := re_u_number.match(a))
            and (m2 := re_u_number.match(b))
            and m["station"] == m2["station"]
        ):
            return m["station"]

        if a == b + " (S)" or a == b + " (tief)":
            return b

    return try_merge(from_name, to_name) or try_merge(to_name, from_name)


def is_one_line_change(from_station, to_station):
    "check if we should collapse a transfer into one line instead of two (if it's the same station)"
    return (
        (from_station["uic"] == to_station["uic"])
        or (from_station["name"] == to_station["name"])
        or merge_names(from_station["name"], to_station["name"])
    )


def shortened_name(previous_name, this_name):
    "if the last station follows the 'Stop , City' convention and we're still in the same city, drop that suffix"
    mprev = re_station_city.match(previous_name)
    mthis = re_station_city.match(this_name)
    # just try out if the first word is a city?
    if not mprev:
        mprev = previous_name.split(" ")
        mprev = {"city": mprev[0], "station": " ".join(mprev[1:])}
    if not mthis:
        mthis = this_name.split(" ")
        mthis = {"city": mthis[0], "station": " ".join(mthis[1:])}

    # special case almost exclusively for "Bahnhof (Bus), Grimma"
    # the (Bahnhof ) prefix in the station regex eats the thing that makes the name
    # make sense here. it would get shown as just (Bus), which is silly
    if mthis["station"] == "(Bus)":
        return this_name

    if mprev["city"] == mthis["city"] and DB.City.find(mprev["city"]):
        if mthis["station"] and not any(
            mthis["station"].casefold().endswith(x)
            for x in ("bf", "bhf", "bahnhof", "bushof")
        ):
            return mthis["station"]
    elif mprev["station"] == mthis["station"] and DB.City.find(mprev["station"]):
        if mthis["city"] and not any(
            mthis["city"].casefold().endswith(x)
            for x in ("bf", "bhf", "bahnhof", "bushof")
        ):
            return mthis["city"]

    return this_name


cities_translated = {
    "Wien": "Vienne",
    "Karlsruhe": "Carlsruhe",
    "Mannheim": "Hommeville",
    "Frankfurt am Main": "Francfort-sur-le-Main",
    "Frankfurt": "Francfort-sur-le-Main",
    "Frankfurt (Main)": "Francfort-sur-le-Main",
    "Frankfurt(M)": "Francfort-sur-le-Main",
    "Eggenstein-Leopoldshafen": "Eggepierre-Port du Leopold",
}

fullnames = {
    "Lessing": "Gotthold Ephraim Lessing",
    "Ettling": "Ettlingen",
    "Mathy": "Karl Mathy",
    "Weinbrenner": "Friedrich Weinbrenner",
    "Bibiena": "Giuseppe Bibiena",
    "Rheinhafen": "Port du Rhin",
    "Universität": "Université",
    "Universitätsklinikum": "Hôpital universitaire",
}


def frenchify(name):
    name = name.split(", ")
    if len(name) > 1:
        if DB.City.find(name[0]):
            city = name[0].strip()
            stopname = name[1].strip()
        else:
            city = name[1].strip()
            stopname = name[0].strip()
    else:
        name = name[0].split(" ")
        if DB.City.find(name[0]) or name[0] in ("KA",):
            city = name[0].strip()
            stopname = " ".join(name[1:]).strip()
        else:
            city = None
            stopname = " ".join(name).strip()

    if city == "KA":
        city = "Karlsruhe"

    if match := re.search(r"(.+) \(.+\)", stopname):
        stopname = match[1]

    if match := re.search(r"(S\+U|S|U) (.+)", stopname):
        stopname = match[2]

    if match := re.search(r"(.+) (Ost|West|Süd)", stopname):
        replace = {"Ost": " Est", "West": " Ouest", "Süd": " Sud"}
        stopname = match[1] + replace[match[2]]

    city = cities_translated.get(city, city)

    hbfs = {
        "Hauptbahnhof",
        "Hbf",
        "Bahnhofsvorplatz",
        "Hauptbahnhof (Vorplatz)",
        "Hauptbf",
    }
    if city and any(hbf in stopname for hbf in hbfs):
        return f"Gare de {city}-ville"
    elif stopname in hbfs:
        return "Gare centrale"
    elif stopname.casefold().endswith("bahnhof"):
        translate = {
            "ost": "Gare de l'Est",
            "west": "Gare de l'Ouest",
            "süd": "Gare du Sud",
            "stadt": "Gare de la ville",
            "alter oeg-": "ancienne gare OEG",
        }
        kind_of_bahnhof = stopname.casefold().removesuffix("bahnhof").strip()
        if not kind_of_bahnhof:
            return f"{city or ''} Gare".strip()
        elif translated := translate.get(kind_of_bahnhof):
            return f"{city or ''} {translated}".strip()
        else:
            return f"{city or ''} Gare du {stopname[:-7]}".strip().removesuffix("-")

    stem = stopname

    if stopname in ("Arbeitsagentur", "Arbeitsamt", "Agentur für Arbeit"):
        stem = "Travail"
    elif match := re.search(r"(.+)(-?kirche)", stopname, re.IGNORECASE):
        stem = f"St {match[1]}"
    elif match := re.search(r"(.+)-(.+)-.+", stopname, re.IGNORECASE):
        stem = f"{match[1]} {match[2]}"
    elif match := re.search(r"(.+)Rathaus", stopname):
        stem = f"{match[1] or city or ''} Hôtel de ville"
    elif match := re.search(
        r"(?:straße|platz|allee|weg) de[rs] (.+)", stopname, re.IGNORECASE
    ):
        stem = match[1]
    elif match := re.search(
        r"(.+)(?:er str|-str|er weg|splatz|er platz|-platz|sweg|-weg|stor|er tor)|(.+)(?:str|platz|weg|zentrum|tor)",
        stopname,
        re.IGNORECASE,
    ):
        stem = match[1] or match[2]

    stem = stem.replace("-", " ").strip()
    return fullnames.get(stem, stem)


def format_travelynx(bot, userid, trips, continue_link=None):
    """the actual formatting function called by message sends and edits
    to render an embed describing the current journey"""
    user = bot.get_user(userid)
    timezone = DB.User.find(user.id).get_timezone()
    dt = datetime.fromtimestamp(
        trips[-1].status["fromStation"]["scheduledTime"], tz=timezone
    )

    desc = ""
    color = None

    def _convert_name(name):
        if translated := DB.CTSStop.translate(name):
            return translated
        else:
            return frenchify(name)

    dt_monthday = (dt.month, dt.day)
    shouldfrench = dt_monthday == (4, 1) or dt_monthday == (7, 14)
    if shouldfrench:
        _conv = _convert_name
    else:
        _conv = lambda n: n

    def _next(statuses, current_index):
        "in the format loop, get the train after the current one or None if we're at the last"
        if (current_index + 1) < len(statuses):
            return statuses[current_index + 1]
        return None

    def _prev(statuses, current_index):
        "in the format loop, get the train before the current one or None if we're at the first"
        if (current_index - 1) >= 0:
            return statuses[current_index - 1]
        return None

    for i, trip in enumerate(trips):
        train = trip.status
        departure = format_time(
            train["fromStation"]["scheduledTime"],
            train["fromStation"]["realTime"],
            timezone=timezone,
        )
        display = get_display(bot, train)
        # compact layout for completed trips
        if continue_link and _next(trips, i):
            if not _prev(trips, i):
                name = _conv(train["fromStation"]["name"])
                prefix_to_add = replace_city_suffix_with_prefix.get(
                    name.split(", ")[-1]
                )
                if prefix_to_add:
                    name = f"{prefix_to_add} {', '.join(name.split(', ')[0:-1])}"
                desc += f"{LineEmoji.COMPACT_JOURNEY_START}{departure} {name}\n"
                desc += f"{LineEmoji.COMPACT_JOURNEY}{LineEmoji.SPACER}"

            # draw only train type and line number in one line
            desc += display["emoji"]
            if display["line"]:
                desc += f" **{display['line']}**"
            # draw an arrow to the next trip in the compact section until the last one in the section
            if _next(trips, i + 1):
                desc += " → "
            else:
                desc += "\n"
            # ignore the rest of the format loop until we're at the last trip of the journey
            continue

        # regular layout for full journey display
        # if we're the first trip of the journey, draw a journey start icon
        if not _prev(trips, i):
            name = _conv(train["fromStation"]["name"])
            prefix_to_add = replace_city_suffix_with_prefix.get(name.split(", ")[-1])
            if prefix_to_add:
                name = f"{prefix_to_add} {', '.join(name.split(', ')[0:-1])}"
            desc += f"{LineEmoji.START}{departure} **{name}**\n"
        elif prev := _prev(trips, i):
            prev_train = prev.status
            # if we've just drawn the last compact mode entry, draw a station
            if continue_link and not _next(trips, i):
                desc += f"{LineEmoji.CHANGE_SAME_STOP}{departure} **{train['fromStation']['name']}**\n"
            # if our trip starts on a different station than the last ended, draw a new station icon
            elif not is_one_line_change(prev_train["toStation"], train["fromStation"]):
                station_name = (
                    merge_names(
                        prev_train["toStation"]["name"], train["fromStation"]["name"]
                    )
                    or train["fromStation"]["name"]
                )
                station_name = _conv(
                    shortened_name(prev_train["toStation"]["name"], station_name)
                )
                desc += f"{LineEmoji.CHANGE_ENTER_STOP}{departure} {station_name}\n"
            # if our trip starts on the same station as the last ended, we've already drawn the change icon
            else:
                pass

        route_link = generate_train_link(train)

        headsign = trip.fetch_headsign()
        # all lines in vienna have overly long HAFAS destinations not consistent with the vehicle display
        # like "Wien Winckelmannstraße (Schwendergasse 61)" when it should just be Winckelmannstraße
        if match := re_remove_vienna_suffixes.match(headsign):
            headsign = _conv(match["name"])
        headsign = _conv(shortened_name(train["fromStation"]["name"], headsign))

        headsign = "» " + headsign

        desc += LineEmoji.RAIL + LineEmoji.SPACER + display["emoji"]
        if route_link:
            headsign = f"[{headsign}]({route_link})"

        if display["line"]:
            desc += f" **{display['line']}**"
        if display["number"] and (
            display["always_show_train_number"]
            or DB.User.find(userid).show_train_numbers
        ):
            desc += f" {display['number']}"
        desc += f" **{headsign}**"

        desc += " ●\n" if train["comment"] else "\n"
        arrival = format_time(
            train["toStation"]["scheduledTime"],
            train["toStation"]["realTime"],
            timezone=timezone,
        )
        station_name = _conv(
            shortened_name(train["fromStation"]["name"], train["toStation"]["name"])
        )
        # if we're on the last trip of the journey, draw an end icon
        if not _next(trips, i):
            desc += f"{LineEmoji.END}{arrival} **{station_name}**\n"

            if composition := trip.status.get("composition"):
                desc += f"{LineEmoji.COMPOSITION} {composition}\n"

            trip_time = timedelta(
                seconds=train["toStation"]["realTime"]
                - train["fromStation"]["realTime"]
            )
            if not trip_time:
                trip_time += timedelta(seconds=30)
            desc += f"{LineEmoji.TRIP_SPEED} {format_delta(trip_time)}"

            length = trip_length(trip)
            if length > 0:
                desc += (
                    f" · {length:.1f}{'km+' if trip.hafas_data.get('beeline', True) else 'km'} · "
                    f"{(length/(trip_time.total_seconds()/3600)):.0f}km/h"
                )
            desc += "\n"
            if messages := trip.hafas_data.get("messages"):
                messages = messages.copy()

                if stop_messages := trip.hafas_data.get("stop_messages"):
                    for stop, smessages in stop_messages.items():
                        messages += smessages

                already = set()
                for message in messages:
                    if message["text"] in already or message["text"].startswith(
                        "Vorankündigung!"
                    ):
                        continue
                    already.add(message["text"])

                    if "type" in message:
                        # hafas
                        if message["type"] == "D":
                            desc += f"{LineEmoji.WARN} {message['text']}\n"
                        elif (
                            message["type"] in ("Q", "L") or message.get("code") == "ZN"
                        ):
                            if match := re_decompose_him.match(message["text"]):
                                if "route" in trip.hafas_data and (
                                    trip.hafas_data["route"][0]["name"] == match["from"]
                                    and trip.hafas_data["route"][-1]["name"]
                                    == match["to"]
                                ):
                                    desc += f"{LineEmoji.INFO} {match['msg']}\n"
                                else:
                                    desc += f"{LineEmoji.INFO} {match['from']} – {match['to']}: {match['msg']}\n"
                            else:
                                desc += f"{LineEmoji.INFO} {message['text']}\n"
                    elif "prioritaet" in message:
                        # dbris
                        if message["prioritaet"] == "NIEDRIG":
                            desc += f"{LineEmoji.INFO} {message['text']}\n"
                        else:
                            desc += f"{LineEmoji.WARN} {message['text']}\n"

            if comment := trip.status["comment"]:
                if len(comment) >= 500:
                    comment = comment[0:500] + "…"
                desc += f"{LineEmoji.COMMENT} _{comment}_\n"

        # draw a transfer instead
        elif next := _next(trips, i):
            next_train = next.status
            # if we don't leave the station to change, draw a single change line
            if is_one_line_change(train["toStation"], next_train["fromStation"]):
                station_name = (
                    merge_names(
                        train["toStation"]["name"], next_train["fromStation"]["name"]
                    )
                    or train["toStation"]["name"]
                )
                station_name = _conv(
                    shortened_name(train["fromStation"]["name"], station_name)
                )
                next_train_departure = format_time(
                    next_train["fromStation"]["scheduledTime"],
                    next_train["fromStation"]["realTime"],
                    timezone=timezone,
                )
                desc += f"{LineEmoji.CHANGE_SAME_STOP}{arrival} → {next_train_departure} {station_name}\n"
            else:
                # if we leave the station, draw the upper part of a two-line change
                desc += f"{LineEmoji.CHANGE_LEAVE_STOP}{arrival} " + f"{station_name}\n"
                train_end_location = (
                    train["toStation"]["latitude"],
                    train["toStation"]["longitude"],
                )
                next_train_start_location = (
                    next_train["fromStation"]["latitude"],
                    next_train["fromStation"]["longitude"],
                )
                change_meters = haversine(
                    train_end_location, next_train_start_location, unit="m"
                )
                if change_meters > 200.0 and not any(
                    lat == lon == 0.0
                    for (lat, lon) in [train_end_location, next_train_start_location]
                ):
                    desc += f"{LineEmoji.CHANGE_WALK}{LineEmoji.SPACER}*— {int(change_meters)} m —*\n"

        # overwrite last set embed color with the current color
        color = discord.Color.from_str(display["color"])

    # end of format loop, finish up embed

    if continue_link:
        desc += f"\n{LineEmoji.DESTINATION} {continue_link}\n"
    else:
        to_time = format_time(
            trips[-1].status["toStation"]["scheduledTime"],
            trips[-1].status["toStation"]["realTime"],
            True,
        )
        desc += f"\n{LineEmoji.DESTINATION} **{_conv(trips[-1].status['toStation']['name'])} {to_time}**\n"

    total_time = timedelta(
        seconds=trips[-1].status["toStation"]["realTime"]
        - trips[0].status["fromStation"]["realTime"]
    )
    if not total_time:
        total_time += timedelta(seconds=30)
    journey_time = timedelta(
        seconds=sum(
            trip.status["toStation"]["realTime"]
            - trip.status["fromStation"]["realTime"]
            for trip in trips
        )
    )
    if not journey_time:
        journey_time += timedelta(seconds=30)
    lengths = [
        trip_length(DB.Trip.find(user.id, zugid(trip.get_unpatched_status())))
        for trip in trips
    ]
    includes_beelines = any(l == 0 for l in lengths) or any(
        DB.Trip.find(user.id, zugid(trip.get_unpatched_status())).hafas_data.get(
            "beeline", True
        )
        for trip in trips
    )
    desc += (
        f"{LineEmoji.TRIP_SUM} {len(trips)} {'trip' if len(trips) == 1 else 'trips'} · "
        f"{format_delta(total_time)} ({format_delta(journey_time)} in transit) · "
        f"{sum(lengths):.1f}km{'+' if includes_beelines else ''} · "
        f"{sum(lengths)/(total_time.total_seconds()/3600):.0f}km/h\n"
    )
    desc += (
        f"-# {format_timezone(timezone)} · "
        + f"{trip.status['backend']['name'] or 'DB'} {trip.status['backend']['type']}"
    )

    map_link = None
    # hafas id, either from travelynx backend directly or via our own hafas data
    if (jid := trip.hafas_data.get("id", trip.status["train"]["id"])) and (
        "#" in jid or "|" in jid
    ):
        jid = urllib.parse.quote(jid)
        from_station = urllib.parse.quote(trip.status["fromStation"]["name"])
        to_station = urllib.parse.quote(trip.status["toStation"]["name"])
        hafas = trip.status["backend"]["name"]
        if hafas is None or trip.status["backend"]["type"] == "travelcrab.friz64.de":
            hafas = "ÖBB"

        # DBRIS
        if hafas == "bahn.de":
            jid = urllib.parse.quote(trip.status["train"]["id"])
            hafas = "&dbris=bahn.de"

        map_link = DB.Link.make(
            f"https://dbf.finalrewind.org/map/{jid}/0?hafas={hafas}"
            + f"&from={from_station}&to={to_station}"
        )
    # travelcrab (non-train checkins, trains covered by ÖBB above) or motis backend
    elif trip.status["backend"]["type"] in ("travelcrab.friz64.de", "MOTIS"):
        if trip.status["backend"]["type"] in ("travelcrab.friz64.de", "MOTIS"):
            map_backend = "transitous"
        else:
            map_backend = trip.status["backend"]["name"]
        motis_id = urllib.parse.quote(trip.status["train"]["id"])
        from_station = urllib.parse.quote(trip.status["fromStation"]["name"])
        to_station = urllib.parse.quote(trip.status["toStation"]["name"])
        map_link = DB.Link.make(
            f"https://dbf.finalrewind.org/map/{motis_id}/0?motis={map_backend}"
            + f"&from={from_station}&to={to_station}"
        )
    elif trip.status["backend"]["type"] == "EFA":
        jid = urllib.parse.quote(trip.status["train"]["id"])
        map_link = DB.Link.make(
            f"https://dbf.finalrewind.org/map/{jid}/0?efa={trip.status['backend']['name']}"
        )

    if map_link:
        desc += f" · [Map]({config['shortener_url']}/{map_link.short_id})"

    backend = trip.status["backend"]
    copy_url = config["travelynx_instance"]
    if backend["type"] == "IRIS-TTS":
        copy_url += (
            f"/s/{trip.status['fromStation']['uic']}?train="
            + urllib.parse.quote(
                f"{trip.status['train']['type']} {trip.status['train']['no']}"
            )
            + "#now"
        )
    elif backend["type"] == "DBRIS":
        if jid := trip.hafas_data.get("id", trip.status["train"]["id"]):
            # filtering for trip doesn't really work rn? removed it
            copy_url += (
                f"/s/A=1@L={trip.status['fromStation']['uic']}@?dbris=bahn.de"
                + f"&timestamp={trip.status['fromStation']['scheduledTime']}#now"
            )
        else:
            copy_url = None
    elif backend["type"] in ("MOTIS", "travelcrab.friz64.de"):
        if from_station_id := trip.hafas_data.get("from_station_id"):
            # filtering for trip doesn't work on travelynx's end, keep it here anyway
            # in case it starts working sometime
            copy_url += (
                f"/s/{from_station_id}?motis={trip.status['backend']['name']}&trip_id="
                + urllib.parse.quote(trip.status["train"]["id"])
                + f"&timestamp={trip.status['fromStation']['scheduledTime']}#now"
            )
        else:
            copy_url = None

    elif backend["type"] == "HAFAS":
        if jid := trip.hafas_data.get("id", trip.status["train"]["id"]):
            copy_url += (
                f"/s/{trip.status['fromStation']['uic']}?hafas={trip.status['backend']['name']}&trip_id="
                + urllib.parse.quote(jid)
                + f"&timestamp={trip.status['fromStation']['scheduledTime']}#now"
            )
        else:
            copy_url = None
    elif backend["type"] == "EFA":
        copy_url += (
            f"/s/{trip.status['fromStation']['uic']}?efa={trip.status['backend']['name']}&trip_id="
            + urllib.parse.quote(trip.status["train"]["id"])
            + f"&timestamp={trip.status['fromStation']['scheduledTime']}#now"
        )
    else:
        copy_url = None

    if copy_url:
        copy_link = DB.Link.make(copy_url)
        desc += f" · [Copy]({config['shortener_url']}/{copy_link.short_id})"

    if shouldfrench:
        embed_title = f"Mon dieu! L'{user.name}, c'{'était' if not trips[-1].status['checkedIn'] else 'est'} en route"
        if _operator := decline_operator_with_article(
            trips[-1].status.get("operator") or trips[-1].hafas_data.get("operator")
        ):
            _operator = _operator.removeprefix(" mit ")
            _operator = (
                _operator.removeprefix("der ").removeprefix("dem ").removeprefix("den ")
            )
            embed_title += f" avec {_operator}"
        embed_title += "! 🇫🇷🇫🇷🇫🇷"
    else:
        embed_title = (
            f"{user.name} {'war' if not trips[-1].status['checkedIn'] else 'ist'}"
        )
        embed_title += decline_operator_with_article(
            trips[-1].status.get("operator") or trips[-1].hafas_data.get("operator")
        )
        embed_title += " unterwegs"

    embed = discord.Embed(
        description=desc,
        color=color,
    ).set_author(
        name=embed_title,
        icon_url=user.avatar.url,
    )

    embed = sillies(bot, trips, embed)

    return embed


def sillies(bot, trips, embed):
    "do funny things with the embed once it's done"

    # sort by "S"+"31", ie train type and line
    # actually sort by emoji+line since the line field is empty on some supported
    # transit networks, so it would count combos for the same train type and ignore the lines
    sortkey = lambda d: f"{d['emoji']}{d['line']}"
    train_lines = sorted([get_display(bot, trip.status) for trip in trips], key=sortkey)
    grouped = []
    for _, group in groupby(train_lines, key=sortkey):
        grouped.append(list(group))
    # get the most used type+line combinations
    grouped = sorted(grouped, key=len, reverse=True)
    if len(grouped[0]) >= 3:
        display = grouped[0][0]
        if display["line"]:
            display["line"] += " "
        embed.description += (
            f"\n### {len(grouped[0])}× {display['emoji']} {display['line'] or ''}COMBO!"
        )

    if trips[-1].hafas_data.get("failedhafas"):
        # embed = embed.set_thumbnail(url="https://i.imgur.com/6pB5Kc6.png")
        embed.description += "\n-# **» ?**: hafas broke, try to update"

    status = trips[-1].status
    stations = status["fromStation"]["name"] + status["toStation"]["name"]
    if "Durlacher Tor" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/6WhzdSp.png")
    if "Mühlburger Tor" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/jGATXUv.jpg")
    if (
        "Wien Floridsdorf" in status["fromStation"]["name"]
        and status["train"]["type"] + status["train"]["line"] == "U6"
    ):
        return embed.set_image(url="https://i.imgur.com/Gul73tp.png")
    if status["train"]["type"].strip() == "ICB":
        return embed.set_image(url="https://i.imgur.com/gH3PSqi.jpeg")
    if "Wien Floridsdorf" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/CSBTb0z.gif")
    if "Bopser, Stuttgart" in stations:
        return embed.set_thumbnail(url="https://i.imgur.com/ynda6jb.png")
    if "Wien Mitte" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/f7dwfpt.gif")
    if "Gumpendorfer Straße" in stations:
        return embed.set_image(url="https://i.imgur.com/FVuvqBc.png")
    if "Ziegelstein" in stations:
        return embed.set_thumbnail(url="https://i.imgur.com/W3mPNEn.gif")
    if "Erlangen" in status["toStation"]["name"]:
        return embed.set_thumbnail(url="https://i.imgur.com/pHp8Sus.png")
    if "Bannwaldallee, Karlsruhe" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/4LQI5ep.jpeg")
    if "Lange Rötterstraße" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/mZf2MfJ.png")
    if "Hôpital" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/cmBFQos.png")
    if "Dalbergstraße" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/P3w72xX.png")
    if (
        any(
            scheckin in status["toStation"]["name"]
            for scheckin in [
                "Wohlgelegen EKZ",
                "Käfertaler Straße",
                "Mannheim-Käfertal",
                "Exerzierplatz",
            ]
        )
        and haversine(
            (status["fromStation"]["latitude"], status["fromStation"]["longitude"]),
            (49.5, 8.5),
        )
        < 2.0
    ):
        return embed.set_image(url="https://i.imgur.com/vUhC6RB.png")
    if "Rosengarten" in status["toStation"]["name"]:
        return embed.set_image(url="https://i.imgur.com/x9Fu9zc.gif")
    if "Handelshafen/Jungbusch" in status["toStation"]["name"]:
        return embed.set_thumbnail(url="https://i.imgur.com/8ot2cdB.png")
    if any(
        ikea in status["toStation"]["name"]
        for ikea in [
            "Weinweg, Karlsruhe",
            "Karlsruhe Weinweg",
            "Gewerbepark Kagran",
            "Place de l'Abattoir",
            "IKEA",
            "Ikea",
        ]
    ):
        return embed.set_thumbnail(url="https://i.imgur.com/9IAgPLd.png")
    if status.get("composition") and ("**612**" in status["composition"]):
        return embed.set_image(url="https://i.imgur.com/2LTmfiW.png")
    if status.get("composition") and (
        "**440**" in status["composition"] or "**441**" in status["composition"]
    ):
        return embed.set_thumbnail(url="https://i.imgur.com/FO6Q5sR.png")
    if status["train"]["type"] == "Schw-B":
        return embed.set_image(url="https://i.imgur.com/8deLTcU.png")
    if status["train"]["line"] == "4" and "uniwuni" in embed.author.name:
        return embed.set_image(url="https://i.imgur.com/zKzgXLp.png")
    if "Homme de Fer" in status["toStation"]["name"]:
        return embed.set_thumbnail(
            url="https://upload.wikimedia.org/wikipedia/commons/4/4c/Potato_heart_mutation.jpg"
        )
    if "Bonn Hbf" in status["toStation"]["name"]:
        return embed.set_thumbnail(url="https://i.imgur.com/xuOnHG9.png")
    if any(
        ba in status["toStation"]["name"]
        for ba in ["Arbeitsagentur", "Arbeitsamt", "Agentur für Arbeit"]
    ):
        return embed.set_image(
            url=random.choice(
                [
                    "https://i.imgur.com/S3mvtbw.png",
                    "https://i.imgur.com/YiSjZMP.png",
                    "https://i.imgur.com/ytLsNRF.png",
                    "https://i.imgur.com/aCzZXLE.png",
                    "https://i.imgur.com/E8drJ9a.png",
                    "https://i.imgur.com/E8drJ9a.png",
                    "https://i.imgur.com/E8drJ9a.png",
                    "https://i.imgur.com/9FZG0qu.png",
                    "https://i.imgur.com/GmOGbQq.png",
                    "https://i.imgur.com/gAFBKjS.png",
                ]
            )
        )

    return embed
