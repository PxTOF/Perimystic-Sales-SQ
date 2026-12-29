"""Where to look, and for which kind of company. Plain lists, so the search also works without any AI: words that people write in their
answers, next to the tags that OpenStreetMap uses for such a company, and the bigger cities of each country with their place on the map."""

from __future__ import annotations

import re

from .exclusions import spoken

# A kind of company: how people call it (the beginning of a word is enough), and its tags on the map.
KINDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("pottery shop", r"potter\w*|ceramic\w*|clay|stoneware", ("shop=pottery", "craft=pottery")),
    ("craft shop", r"hand ?made|hand ?craft\w*|crafts?|artisan\w*|makers?", ("shop=craft", "shop=gift", "shop=pottery")),
    ("jewellery shop", r"jewel\w*", ("shop=jewelry", "craft=jeweller")),
    ("clothes shop", r"cloth\w*|fashion|apparel|garments?|boutiques?|streetwear|menswear|womenswear", ("shop=clothes", "shop=boutique", "shop=fashion")),
    ("shoe shop", r"shoes?|footwear|sneakers?", ("shop=shoes",)),
    ("bag shop", r"bags?|leather\w*|luggage", ("shop=bag", "shop=leather")),
    ("furniture shop", r"furniture", ("shop=furniture", "craft=cabinet_maker")),
    ("home decoration shop", r"home ?decor\w*|decor|decoration\w*|interiors?|homeware|houseware|home goods", ("shop=interior_decoration", "shop=houseware")),
    ("candle shop", r"candles?", ("shop=candles",)),
    ("beauty shop", r"beauty|cosmetics?|skin ?care|soaps?|make ?up", ("shop=cosmetics", "shop=beauty")),
    ("perfume shop", r"perfum\w*|fragranc\w*", ("shop=perfumery",)),
    ("toy shop", r"toys?", ("shop=toys",)),
    ("book shop", r"books?|bookshops?|bookstores?", ("shop=books",)),
    ("stationery shop", r"stationer\w*", ("shop=stationery",)),
    ("bicycle shop", r"bicycles?|bikes?|cycling", ("shop=bicycle",)),
    ("sports shop", r"sports?|sportswear|outdoor", ("shop=sports", "shop=outdoor")),
    ("flower shop", r"florists?|flowers?", ("shop=florist",)),
    ("garden shop", r"gardens?|plants?|nurser(?:y|ies)", ("shop=garden_centre",)),
    ("bakery", r"baker\w*|bread|pastr\w*|cakes?", ("shop=bakery", "shop=pastry")),
    ("coffee company", r"coffee|roaster\w*|cafes?", ("shop=coffee", "craft=coffee_roaster", "amenity=cafe")),
    ("restaurant", r"restaurants?|diners?|bistros?", ("amenity=restaurant",)),
    ("chocolate shop", r"chocolat\w*|confection\w*|sweets|candy", ("shop=chocolate", "shop=confectionery")),
    ("tea shop", r"tea", ("shop=tea",)),
    ("food shop", r"food|delicatessens?|delis?|organic|cheese|spices?|snacks?", ("shop=deli", "shop=cheese", "shop=health_food", "shop=spices")),
    ("wine shop", r"wines?|winer(?:y|ies)", ("shop=wine", "craft=winery")),
    ("brewery", r"brewer\w*|beers?", ("craft=brewery", "microbrewery=yes")),
    ("alcohol shop", r"alcohol\w*|liquor|spirits", ("shop=alcohol", "shop=wine", "craft=brewery", "craft=winery", "craft=distillery", "amenity=bar", "amenity=pub")),
    ("tobacco shop", r"tobacco|vap(?:e|es|ing)|cigar\w*", ("shop=tobacco", "shop=e-cigarette")),
    ("hotel", r"hotels?|resorts?|hospitality", ("tourism=hotel",)),
    ("guest house", r"guest ?houses?|hostels?|bed and breakfasts?|b&bs?|homestays?", ("tourism=guest_house", "tourism=hostel")),
    ("gym", r"gyms?|fitness|yoga|pilates|crossfit", ("leisure=fitness_centre", "sport=yoga")),
    ("dentist", r"dentists?|dental", ("amenity=dentist", "healthcare=dentist")),
    ("clinic", r"clinics?|doctors?|medical|physio\w*", ("amenity=clinic", "amenity=doctors", "healthcare=physiotherapist")),
    ("hospital", r"hospitals?", ("amenity=hospital",)),
    ("vet", r"vets?|veterinar\w*", ("amenity=veterinary",)),
    ("pet shop", r"pets?", ("shop=pet", "shop=pet_grooming")),
    ("hairdresser", r"hair ?dress\w*|hair ?salons?|barbers?|salons?", ("shop=hairdresser",)),
    ("spa", r"spas?|massage\w*|wellness", ("leisure=spa", "shop=massage")),
    ("tattoo studio", r"tattoo\w*", ("shop=tattoo",)),
    ("art gallery", r"galler(?:y|ies)|art|artists?", ("tourism=gallery", "shop=art")),
    ("museum", r"museums?", ("tourism=museum",)),
    ("photographer", r"photograph\w*", ("craft=photographer", "shop=photo")),
    ("tailor", r"tailors?|sewing", ("shop=tailor", "craft=tailor", "craft=dressmaker")),
    ("carpenter", r"carpent\w*|wood ?work\w*|joiner(?:y|s)", ("craft=carpenter",)),
    ("builder", r"builders?|construction|roof\w*|plumb\w*|electricians?", ("craft=builder", "craft=roofer", "craft=plumber", "craft=electrician")),
    ("architect", r"architect\w*", ("office=architect",)),
    ("law firm", r"law ?firms?|lawyers?|solicitors?|attorneys?", ("office=lawyer",)),
    ("accountant", r"account(?:ants?|ing)|bookkeep\w*|tax advis\w*", ("office=accountant", "office=tax_advisor")),
    ("estate agent", r"real estate|estate agents?|realtors?|propert(?:y|ies)", ("office=estate_agent",)),
    ("software company", r"software|saas|it compan\w*|tech\w*|start ?ups?|apps?", ("office=it",)),
    ("consultant", r"consult\w*", ("office=consulting",)),
    ("insurance office", r"insurance", ("office=insurance",)),
    ("marketing agency", r"advertis\w*|marketing|agenc(?:y|ies)", ("office=advertising_agency",)),
    ("travel agency", r"travel|tour operators?|tours?", ("shop=travel_agency", "office=travel_agent")),
    ("coworking space", r"co ?working", ("amenity=coworking_space", "office=coworking")),
    ("school", r"schools?|kindergartens?|colleges?|universit\w*", ("amenity=school", "amenity=kindergarten", "amenity=college", "amenity=university")),
    ("language school", r"language schools?|courses?|training", ("amenity=language_school", "amenity=training")),
    ("music shop", r"music\w*|instruments?", ("shop=musical_instrument", "amenity=music_school")),
    ("electronics shop", r"electronics?|gadgets?|phones?", ("shop=electronics", "shop=mobile_phone")),
    ("optician", r"opticians?|glasses|eyewear", ("shop=optician",)),
    ("car company", r"cars?|automotive|garages?|vehicles?", ("shop=car", "shop=car_repair")),
    ("company", r"manufactur\w*|factor(?:y|ies)|b2b|compan(?:y|ies)|business(?:es)?", ("office=company",)),
    ("shop", r"shops?|stores?|retail\w*|brands?|e ?commerce|d2c|dtc", ("shop=gift", "shop=clothes", "shop=interior_decoration", "shop=craft", "shop=cosmetics")),
)  # fmt: skip
WIDE = ("company", "shop")  # these say little, so they count only when no other kind is named
TAG = re.compile(r"(?:shop|craft|office|amenity|tourism|leisure|healthcare)=[a-z][a-z_\-]{1,29}")  # what an AI may ask the map for
_KINDS = tuple((name, re.compile(rf"\b(?:{words})\b"), tags) for name, words, tags in KINDS)

# Each country: its short name on the map, how people call it, and some cities with latitude and longitude.
COUNTRIES: dict[str, tuple[str, tuple[tuple[str, float, float], ...]]] = {
    "PT": ("portugal", (("Lisbon", 38.72, -9.14), ("Porto", 41.15, -8.61), ("Braga", 41.55, -8.42), ("Coimbra", 40.21, -8.43))),
    "ES": ("spain", (("Madrid", 40.42, -3.70), ("Barcelona", 41.39, 2.17), ("Valencia", 39.47, -0.38), ("Seville", 37.39, -5.98))),
    "FR": ("france", (("Paris", 48.86, 2.35), ("Lyon", 45.76, 4.84), ("Marseille", 43.30, 5.37), ("Bordeaux", 44.84, -0.58), ("Nantes", 47.22, -1.55))),
    "DE": ("germany|deutschland", (("Berlin", 52.52, 13.40), ("Hamburg", 53.55, 9.99), ("Munich", 48.14, 11.58), ("Cologne", 50.94, 6.96), ("Leipzig", 51.34, 12.37))),
    "AT": ("austria", (("Vienna", 48.21, 16.37), ("Graz", 47.07, 15.44), ("Salzburg", 47.80, 13.04))),
    "CH": ("switzerland", (("Zurich", 47.38, 8.54), ("Geneva", 46.20, 6.14), ("Basel", 47.56, 7.59), ("Bern", 46.95, 7.45))),
    "IT": ("italy", (("Milan", 45.46, 9.19), ("Rome", 41.90, 12.50), ("Florence", 43.77, 11.26), ("Turin", 45.07, 7.69), ("Bologna", 44.49, 11.34))),
    "NL": ("netherlands|holland", (("Amsterdam", 52.37, 4.90), ("Rotterdam", 51.92, 4.48), ("Utrecht", 52.09, 5.12))),
    "BE": ("belgium", (("Brussels", 50.85, 4.35), ("Antwerp", 51.22, 4.40), ("Ghent", 51.05, 3.72))),
    "GB": ("united kingdom|uk|great britain|britain|england|scotland|wales", (("London", 51.51, -0.12), ("Manchester", 53.48, -2.24), ("Bristol", 51.45, -2.59), ("Edinburgh", 55.95, -3.19), ("Brighton", 50.83, -0.14))),
    "IE": ("ireland", (("Dublin", 53.35, -6.26), ("Cork", 51.90, -8.47), ("Galway", 53.27, -9.05))),
    "DK": ("denmark", (("Copenhagen", 55.68, 12.57), ("Aarhus", 56.16, 10.20))),
    "SE": ("sweden", (("Stockholm", 59.33, 18.07), ("Gothenburg", 57.71, 11.97), ("Malmo", 55.60, 13.00))),
    "NO": ("norway", (("Oslo", 59.91, 10.75), ("Bergen", 60.39, 5.32))),
    "FI": ("finland", (("Helsinki", 60.17, 24.94), ("Tampere", 61.50, 23.76))),
    "PL": ("poland", (("Warsaw", 52.23, 21.01), ("Krakow", 50.06, 19.94), ("Wroclaw", 51.11, 17.03))),
    "CZ": ("czech republic|czechia", (("Prague", 50.08, 14.44), ("Brno", 49.20, 16.61))),
    "HU": ("hungary", (("Budapest", 47.50, 19.04),)),
    "GR": ("greece", (("Athens", 37.98, 23.73), ("Thessaloniki", 40.64, 22.94))),
    "RO": ("romania", (("Bucharest", 44.43, 26.10), ("Cluj-Napoca", 46.77, 23.60))),
    "HR": ("croatia", (("Zagreb", 45.81, 15.98), ("Split", 43.51, 16.44))),
    "EE": ("estonia", (("Tallinn", 59.44, 24.75),)), "LV": ("latvia", (("Riga", 56.95, 24.11),)), "LT": ("lithuania", (("Vilnius", 54.69, 25.28),)),
    "TR": ("turkey|turkiye", (("Istanbul", 41.01, 28.98), ("Izmir", 38.42, 27.14), ("Ankara", 39.93, 32.86))),
    "US": ("united states|usa|us|america", (("New York", 40.73, -73.99), ("Los Angeles", 34.05, -118.25), ("Portland", 45.52, -122.68), ("Austin", 30.27, -97.74), ("Chicago", 41.88, -87.63), ("San Francisco", 37.77, -122.42), ("Seattle", 47.61, -122.33))),
    "CA": ("canada", (("Toronto", 43.65, -79.38), ("Vancouver", 49.28, -123.12), ("Montreal", 45.50, -73.57))),
    "MX": ("mexico", (("Mexico City", 19.43, -99.13), ("Guadalajara", 20.67, -103.35))),
    "BR": ("brazil", (("Sao Paulo", -23.55, -46.63), ("Rio de Janeiro", -22.91, -43.17))),
    "AR": ("argentina", (("Buenos Aires", -34.60, -58.38),)), "CO": ("colombia", (("Bogota", 4.71, -74.07), ("Medellin", 6.24, -75.58))),
    "IN": ("india", (("Mumbai", 19.08, 72.88), ("New Delhi", 28.61, 77.21), ("Bengaluru", 12.97, 77.59), ("Jaipur", 26.91, 75.79), ("Pune", 18.52, 73.86), ("Hyderabad", 17.39, 78.49), ("Chennai", 13.08, 80.27), ("Kolkata", 22.57, 88.36), ("Ahmedabad", 23.02, 72.57))),
    "AE": ("united arab emirates|uae|emirates", (("Dubai", 25.20, 55.27), ("Abu Dhabi", 24.45, 54.38))),
    "SG": ("singapore", (("Singapore", 1.29, 103.85),)), "JP": ("japan", (("Tokyo", 35.68, 139.76), ("Osaka", 34.69, 135.50), ("Kyoto", 35.01, 135.77))),
    "ID": ("indonesia", (("Jakarta", -6.21, 106.85), ("Denpasar", -8.65, 115.22))), "TH": ("thailand", (("Bangkok", 13.75, 100.50), ("Chiang Mai", 18.79, 98.98))),
    "MY": ("malaysia", (("Kuala Lumpur", 3.14, 101.69),)), "PH": ("philippines", (("Manila", 14.60, 120.98),)), "VN": ("vietnam", (("Hanoi", 21.03, 105.85), ("Ho Chi Minh City", 10.78, 106.70))),
    "AU": ("australia", (("Melbourne", -37.81, 144.96), ("Sydney", -33.87, 151.21), ("Brisbane", -27.47, 153.03), ("Perth", -31.95, 115.86))),
    "NZ": ("new zealand", (("Auckland", -36.85, 174.76), ("Wellington", -41.29, 174.78))),
    "ZA": ("south africa", (("Cape Town", -33.92, 18.42), ("Johannesburg", -26.20, 28.05))), "KE": ("kenya", (("Nairobi", -1.29, 36.82),)), "NG": ("nigeria", (("Lagos", 6.45, 3.39),)),
}  # fmt: skip
REGIONS = {
    r"europe|european union|eu": "DE ES FR IT NL PT AT BE DK SE IE GR PL CZ GB",
    r"scandinavia|nordics?|nordic countries": "DK SE NO FI",
    r"dach|german speaking": "DE AT CH",
    r"baltics?": "EE LV LT",
    r"north america": "US CA",
    r"latin america|south america": "MX BR AR CO",
    r"asia": "IN SG JP TH ID MY VN PH",
    r"middle east|gulf": "AE TR",
    r"africa": "ZA KE NG",
}
WORLD = "GB US DE IN AU FR CA NL ES"  # when no place is named, or you work everywhere
ALSO = {"bangalore": "Bengaluru", "bombay": "Mumbai", "delhi": "New Delhi", "nyc": "New York", "lisboa": "Lisbon", "wien": "Vienna", "munchen": "Munich", "koln": "Cologne",
        "roma": "Rome", "milano": "Milan", "firenze": "Florence", "sevilla": "Seville", "bali": "Denpasar", "madras": "Chennai", "calcutta": "Kolkata"}  # fmt: skip


def kinds(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """The kinds of companies that are named in the words, the clear ones before the wide ones."""
    words = spoken(text)
    found = [(name, tags) for name, look, tags in _KINDS if look.search(words)]
    clear = [x for x in found if x[0] not in WIDE]
    return clear or found


def _turns(countries: list[str]) -> list[tuple[str, float, float]]:
    """The first city of each country, then the second of each, so a big region is not one country for weeks."""
    lists = [COUNTRIES[c][1] for c in countries]
    return [cities[n] for n in range(max(map(len, lists), default=0)) for cities in lists if n < len(cities)]


def cities(text: str) -> tuple[list[tuple[str, float, float]], bool]:
    """(cities to look in, did the words name a place that is known here?). A named city comes before its country, and that before a region."""
    words = f" {spoken(text)} "
    named = lambda pattern: bool(re.search(rf"\b(?:{pattern})\b", words))
    every = [(c, city) for c, (_, there) in COUNTRIES.items() for city in there]
    out = [city for _, city in every if named(re.escape(spoken(city[0])))]
    out += [city for other, name in ALSO.items() if named(other) for _, city in every if city[0] == name]
    if not out:
        out = _turns([c for c, (names, _) in COUNTRIES.items() if named(names)])
    if not out:
        out = _turns(list(dict.fromkeys(c for names, all_ in REGIONS.items() if named(names) for c in all_.split())))
    return (list(dict.fromkeys(out)), True) if out else (_turns(WORLD.split()), False)
