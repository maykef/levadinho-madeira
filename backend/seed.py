"""Hand-curated records for the knowledge store: sources, exact fees, and the few facts that live in no
machine-readable file yet. Every value here is copied from bot/pr1_facts.md / bot/transport_facts.md (which cite
the official sources); change both together. load.py reads this module."""

SOURCES = [
    # id, name, publisher, url, licence, kind
    ("ifcn_warnings", "IFCN trail warnings list (Percursos Pedestres – Avisos)", "IFCN",
     "https://ifcn.madeira.gov.pt/pt/?view=article&id=627:percursos-pedestres-avisos&catid=146:avisos", None, "official"),
    ("ifcn_panels", "IFCN trailhead information panels", "IFCN",
     "https://ifcn.madeira.gov.pt/en/atividades-de-natureza/percursos-pedestres-recomendados/percursos-pedestres-recomendados.html", None, "official"),
    ("ifcn_fees_faq", "IFCN fees FAQ (classified walking routes)", "IFCN",
     "https://ifcn.madeira.gov.pt/en/atividades-de-natureza/percursos-pedestres-recomendados/faq-s-taxas-percursos-pedestres-classificados/frequently-asked-questions-fees-classified-walking-routes.html",
     None, "official"),
    ("portaria_48_2026", "Portaria 48/2026 (republishes Portaria 801/2025)", "Região Autónoma da Madeira",
     "https://ifcn.madeira.gov.pt/images/Doc_Artigos/Legislacao/Portarias/Port48ISerie027_2026.pdf", None, "official"),
    ("dlr_24_2022", "Decreto Legislativo Regional 24/2022/M", "Região Autónoma da Madeira",
     "https://ifcn.madeira.gov.pt/images/Doc_Artigos/Legislacao/Decretos/DLR_14_2022_M_Percursos_Pedestres.pdf", None, "official"),
    ("simplifica", "SIMplifica (trail booking)", "Governo Regional da Madeira",
     "https://simplifica.madeira.gov.pt/services/78-82-259", None, "official"),
    ("visitmadeira", "Visit Madeira hiking pages", "Associação de Promoção da Madeira",
     "https://visitmadeira.com/en/what-to-do/nature-seekers/activities/hiking/", None, "official"),
    ("visitmadeira_taxis", "Visit Madeira: taxis", "Associação de Promoção da Madeira",
     "https://www.visitmadeira.com/pt/meios-de-transporte/taxis/", None, "official"),
    ("ipma", "IPMA weather stations (open data)", "IPMA", "https://api.ipma.pt/", None, "official"),
    ("horarios_funchal_areeiro", "Horários do Funchal: Pico do Areeiro service", "Horários do Funchal",
     "https://www.horariosdofunchal.pt/index.php/viajar/pico-do-areeiro", None, "official"),
    ("siga", "SIGA: operators' bus timetables", "Região Autónoma da Madeira", "https://siga.madeira.gov.pt/horarios", None, "official"),
    ("open_meteo", "Open-Meteo multi-model forecast", "Open-Meteo", "https://open-meteo.com/", "CC BY 4.0", "official"),
    ("levadinho_research", "Levadinho verified research (from the official sources listed with each fact)", "Levadinho",
     "https://levadinho-madeira.com/about/", None, "curated"),
    ("levadinho_site", "levadinho-madeira.com", "Levadinho", "https://levadinho-madeira.com/", None, "site"),
    ("levadinho_guide", "Levadinho's guide (first-hand field knowledge of the owner, a Madeiran guide)", "Levadinho",
     "https://levadinho-madeira.com/about/", None, "curated"),
    # Funchal and the island (2026-10-10: every fact the bot uses lives here)
    ("funchal_places", "Opening hours of Funchal's places (each place's own website, listed with it)", "Levadinho",
     "https://levadinho-madeira.com/funchal/", None, "curated"),
    ("frentemar", "Frente MarFunchal (lidos and sea pools)", "Frente MarFunchal", "https://frentemarfunchal.pt/", None, "official"),
    ("horarios_funchal", "Horários do Funchal (city buses, GTFS)", "Horários do Funchal", "https://www.horariosdofunchal.pt/", None, "official"),
    ("apram", "APRAM: ship movements in Funchal port", "APRAM – Portos da Madeira", "https://www.apram.pt/", None, "official"),
    ("funchal_events", "Funchal events (cultura.funchal.pt, eventsmadeira.com)", "Câmara Municipal do Funchal / Events Madeira",
     "https://cultura.funchal.pt/", None, "official"),
    ("netmadeira", "NetMadeira webcams", "NetMadeira", "https://www.netmadeira.com/webcams", None, "official"),
]

L = lambda en, pt, fr, de, pl: {"en": en, "pt": pt, "fr": fr, "de": de, "pl": pl}

FEES = [
    # item, amount, label, applies_to, conditions, source
    ("pr_standard", 4.50, L("Standard PR trail, on your own", "Percurso PR normal, por conta própria", "Sentier PR standard, en individuel",
                            "Normaler PR-Weg, auf eigene Faust", "Standardowy szlak PR, samodzielnie"),
     "every IFCN-fee PR trail except PR1", None, "portaria_48_2026"),
    ("pr_operator", 3.00, L("Standard PR trail, booked by a protocol operator", "Percurso PR normal, reservado por operador com protocolo",
                            "Sentier PR standard, réservé par un opérateur conventionné", "Normaler PR-Weg, über einen Vertragsanbieter gebucht",
                            "Standardowy szlak PR, rezerwacja przez operatora z umową"),
     "every IFCN-fee PR trail except PR1", {"note": "Only the operator can book at this rate."}, "portaria_48_2026"),
    ("pr1_full", 10.50, L("PR1 full route (Areeiro → Pico Ruivo), on your own", "PR1 completo (Areeiro → Pico Ruivo), por conta própria",
                          "PR1 complet (Areeiro → Pico Ruivo), en individuel", "PR1 komplett (Areeiro → Pico Ruivo), auf eigene Faust",
                          "PR1 cały (Areeiro → Pico Ruivo), samodzielnie"),
     "PR1", {"includes": "PR1.1, PR1.2 and PR1.3 at no extra fee"}, "portaria_48_2026"),
    ("pr1_section", 4.50, L("PR1 Areeiro–Pedra Rija only, on your own", "PR1 só Areeiro–Pedra Rija, por conta própria",
                            "PR1 Areeiro–Pedra Rija seulement, en individuel", "PR1 nur Areeiro–Pedra Rija, auf eigene Faust",
                            "PR1 tylko Areeiro–Pedra Rija, samodzielnie"),
     "PR1", None, "portaria_48_2026"),
    ("pr1_operator", 7.00, L("PR1 full route, booked by a protocol operator", "PR1 completo, reservado por operador com protocolo",
                             "PR1 complet, réservé par un opérateur conventionné", "PR1 komplett, über einen Vertragsanbieter gebucht",
                             "PR1 cały, rezerwacja przez operatora z umową"),
     "PR1", {"note": "Only the operator can book at this rate."}, "portaria_48_2026"),
    ("pr1_section_operator", 3.00, L("PR1 Areeiro–Pedra Rija only, booked by a protocol operator",
                                     "PR1 só Areeiro–Pedra Rija, reservado por operador com protocolo",
                                     "PR1 Areeiro–Pedra Rija seulement, réservé par un opérateur conventionné",
                                     "PR1 nur Areeiro–Pedra Rija, über einen Vertragsanbieter gebucht",
                                     "PR1 tylko Areeiro–Pedra Rija, rezerwacja przez operatora z umową"),
     "PR1", {"note": "Only the operator can book at this rate."}, "portaria_48_2026"),
    ("multi_1day", 9.00, L("Two or more trails in one day", "Dois ou mais percursos no mesmo dia", "Deux sentiers ou plus le même jour",
                           "Zwei oder mehr Wege an einem Tag", "Dwa lub więcej szlaków jednego dnia"),
     "every IFCN-fee PR trail except PR1",
     {"note": "Not a pass: every trail still needs its own booking; SIMplifica applies the cheapest combination when they are in one booking. PR1 (even the Pedra Rija ticket) is never included."},
     "portaria_48_2026"),
    ("multi_3day", 22.50, L("Trails over 3 days", "Percursos em 3 dias", "Sentiers sur 3 jours", "Wege an 3 Tagen", "Szlaki przez 3 dni"),
     "every IFCN-fee PR trail except PR1", {"note": "Same rules as the one-day rate; PR1 never included."}, "portaria_48_2026"),
    ("multi_7day", 52.50, L("Trails over 7 days", "Percursos em 7 dias", "Sentiers sur 7 jours", "Wege an 7 Tagen", "Szlaki przez 7 dni"),
     "every IFCN-fee PR trail except PR1", {"note": "Same rules as the one-day rate; PR1 never included."}, "portaria_48_2026"),
    ("exempt", 0.00, L("Free, but must still be on the booking", "Grátis, mas tem de constar da reserva", "Gratuit, mais doit figurer sur la réservation",
                       "Kostenlos, muss aber in der Buchung stehen", "Bezpłatnie, ale trzeba być w rezerwacji"),
     "every IFCN-fee PR trail",
     {"who": ["children 12 and under", "Madeira residents", "people with a certified disability of 60% or more, plus one accompanying guardian"]},
     "portaria_48_2026"),
    ("fine_no_ticket", 250.00, L("Fine for walking an IFCN trail without a valid ticket (individuals)",
                                 "Coima por percorrer um percurso do IFCN sem bilhete válido (pessoas singulares)",
                                 "Amende pour un sentier IFCN sans billet valable (particuliers)",
                                 "Bußgeld für einen IFCN-Weg ohne gültiges Ticket (Privatpersonen)",
                                 "Grzywna za przejście szlaku IFCN bez ważnego biletu (osoby fizyczne)"),
     "every IFCN classified trail",
     {"max_eur": 2500.00, "note": "An administrative offence (Portaria 801/2025 art. 10; DLR 24/2022/M art. 13). Entering a closed trail carries the same range. Never say 'up to €250'."},
     "dlr_24_2022"),
    ("bus_areeiro", 12.00, L("Public bus Funchal ↔ Pico do Areeiro, adult one way", "Autocarro Funchal ↔ Pico do Areeiro, adulto, ida",
                            "Bus Funchal ↔ Pico do Areeiro, adulte, aller simple", "Bus Funchal ↔ Pico do Areeiro, Erwachsene, einfache Fahrt",
                            "Autobus Funchal ↔ Pico do Areeiro, dorosły, w jedną stronę"),
     "Horários do Funchal Pico do Areeiro service", {"return_eur": 20.00, "child_6_12_eur": [6.00, 12.00], "double_2_people_eur": [20.00, 35.00], "family_group_5_people_eur": [50.00, 90.00], "note": "Prices one way / return; children up to 5 free; a return ticket is valid only on the day of issue. Bought on board only, cash or card; carry cash in case the card machine isn't working (Levadinho's guide). Seat reservation by phone only, 291 705 555, 7 to 2 working days before, only from the departure stops (AV M Soares, Pico do Areeiro). Summit shuttle CAM Florestal – Parque Pico do Areeiro – Radar roundabout: every 15 min 06:40–08:30 and 09:50–14:15, €2.00 per trip, leaves with at least 4 passengers."},
     "horarios_funchal_areeiro"),
]

# The PR1 bus (Horários do Funchal, "Pico do Areeiro" service): daily except 25 December. New service from 1 Dec 2026
# (operator page checked 30 Nov 2026): 3 runs up, 3 down, last down 14:15; the operator says summer and winter differ.
AREEIRO_BUS = [
    # dep, arr, from, to, leg, valid_from, valid_to
    ("06:00", "06:45", "Funchal (Teleférico-Término 4A)", "Pico do Areeiro (Radar roundabout)", "there", None, "2026-11-30"),
    ("13:30", "14:15", "Funchal (Teleférico-Término 4A)", "Pico do Areeiro (Radar roundabout)", "there", None, "2026-11-30"),
    ("12:15", None, "Pico do Areeiro (Radar roundabout)", "Funchal", "back", None, "2026-11-30"),
    ("18:00", None, "Pico do Areeiro (Radar roundabout)", "Funchal", "back", "2026-10-25", "2026-11-30"),
    ("05:40", "06:45", "Funchal (AV M Soares)", "Pico do Areeiro (Radar roundabout)", "there", "2026-12-01", None),
    ("06:00", "06:45", "Funchal (Teleférico-Término 4A)", "Pico do Areeiro (Radar roundabout)", "there", "2026-12-01", None),
    ("08:30", "10:00", "Funchal (AV M Soares)", "Pico do Areeiro (Radar roundabout)", "there", "2026-12-01", None),
    ("09:00", "10:00", "Funchal (Teleférico-Término 4A)", "Pico do Areeiro (Radar roundabout)", "there", "2026-12-01", None),
    ("10:15", "11:40", "Funchal (AV M Soares)", "Pico do Areeiro (Radar roundabout)", "there", "2026-12-01", None),
    ("10:40", "11:40", "Funchal (Teleférico-Término 4A)", "Pico do Areeiro (Radar roundabout)", "there", "2026-12-01", None),
    ("08:30", "09:45", "Pico do Areeiro (Radar roundabout)", "Funchal (AV M Soares)", "back", "2026-12-01", None),
    ("11:50", "13:05", "Pico do Areeiro (Radar roundabout)", "Funchal (AV M Soares)", "back", "2026-12-01", None),
    ("14:15", "15:30", "Pico do Areeiro (Radar roundabout)", "Funchal (AV M Soares)", "back", "2026-12-01", None),
]

ISLAND_TAXIS = [
    # id, kind, town, name, phones, url, source
    ("aitram", "taxi_island", None, "AITRAM", ["+351 291 765 760"], None, "visitmadeira_taxis"),
    ("taxis_madeira", "taxi_island", "Funchal", "Táxis Madeira", ["+351 291 764 476"], "https://taxismadeira.pt", "visitmadeira_taxis"),
]

# General transport facts (from bot/transport_facts.md), English; the bot answers in the visitor's language.
TRANSPORT_FACTS = [
    ("taxi_fares", "taxi", None,
     "Taxis charge by the meter at the official regulated tariff (Convention 1/2019 between the Region's transport authority "
     "IMT-RAM and the taxi associations, amended September 2025, in force from 1 January 2026; nights, weekends and holidays "
     "cost more). There is no fixed price per route and the exact 2026 figures are not confirmed: ask for a quote when "
     "booking and for a receipt. Taxis are paid in cash, so carry enough.", "levadinho_research"),
    ("taxi_no_wait", "taxi", None,
     "At Achada do Teixeira (PR1's finish) taxis usually wait in the daytime, and a shared ride back to Pico do Areeiro "
     "costs about €15–20 per person. There is phone signal there; if no taxi is waiting, wait about 20 minutes before calling Táxis Santana (Levadinho's guide). At other trailheads, and for an early, late or "
     "off-season finish, book a set pick-up time before you start. The taxi numbers are as printed on IFCN's "
     "trailhead panels, which are undated.", "ifcn_panels"),
    ("taxi_choice", "taxi", None,
     "Give the rank nearest the pick-up place and, when different, the rank of the town the visitor is going to; they are "
     "alternatives for the same trip. Call both, ask each for a quote, book the better one. EXCEPTION: pick-ups at "
     "Achada do Teixeira are done by the local Santana taxis only (taxi territories are respected; the Funchal rank's "
     "own site says so) — for a pick-up there give Táxis Santana alone, whatever the destination.", "levadinho_research"),
    ("taxi_airport", "taxi", None,
     "Madeira Airport is in Santa Cruz. No airport rank is in our data: use the rank of the town the visitor is going to "
     "plus the island-wide contacts (AITRAM, Táxis Madeira).", "levadinho_research"),
    ("transfer_hotel", "transfer", None,
     "The simplest way to book a transfer is through the hotel reception. Levadinho does not name, recommend or book "
     "transfer companies. Without a hotel (private rental), book a taxi for a set time.", "levadinho_research"),
    ("drive_times", "transfer", None,
     "Never invent driving or taxi times. Sourced times (our one-day page, from the taxi loop): Funchal → Eira do "
     "Serrado/Curral das Freiras about 30 min; Curral → Cabo Girão about 35 min; Cabo Girão → Câmara de Lobos about "
     "10 min; the whole viewpoints loop is a 6-hour day (~56 km; drivers quoted about €160 in October 2026 — "
     "indicative, not a tariff). The western trailheads (Rabaçal, Fanal, Paul da Serra) and the north coast are well "
     "over an hour's drive from Funchal each way. No other road times are in our data: say so rather than guess.",
     "levadinho_research"),
    ("cruise_day", "transfer", None,
     "A cruise passenger with one day ashore: recommend the one-day plan — the viewpoints taxi loop (about 6 hours "
     "door to door from the terminal) or Funchal and Monte on foot and by cable car — not a distant levada. Keep a "
     "margin of at least an hour before all-aboard. Our data on ships in port is context only: never assume which "
     "ship the visitor is on or their hours ashore — ask, or answer in general terms.", "levadinho_research"),
    ("bus_scope", "bus", None,
     "Bus times come only from the operators' printed timetables in our data. If there is no bus in our data from the "
     "visitor's town, say so and give the taxi option. No buses on 25 December.", "siga"),
]

# The owner's first-hand answers (2026-10-26, notes on the page-2 question set): id, topic, subject, text. Source
# levadinho_guide. Topics route them to the tools: fees_booking → fees_and_rules, taxi/transfer → transport,
# getting_back → transport + fees_and_rules(one_way), car → transport/trail_facts for Areeiro, subject → trail_facts.
AREEIRO_CAR = ("We advise against driving to Pico do Areeiro for sunrise: the car park at the summit is small and is full "
               "very early (assume it is busy), and you can't park at the Radar roundabout. The road is public but steep "
               "and narrow, can be icy in winter, and is best not driven at night; the drive from Funchal takes about 30 "
               "minutes. Take a taxi instead (Funchal → Pico do Areeiro about €35 per car, indicative; Táxis Madeira "
               "+351 291 764 476) or a transfer.")
# "Or leave the car at Achada do Teixeira, where PR1 ends, and take a taxi up" is NOT stored here: it is true only
# while the full PR1 is open, so kbtools adds it from the live status (PR1_CAR_ACHADA, _pr1_car_extra). 23 Nov real chat:
# PR1 closed beyond Pedra Rija and the bot still gave it.
OWNER_FACTS = [
    ("areeiro_car", "car", "PR1", AREEIRO_CAR),
    ("pr1_slots", "fees_booking", "PR1", "PR1 entry slots on SIMplifica run from 07:00 to 16:00, every 30 minutes."),
    ("pr1_crowds", "sunrise", "PR1", "The sunrise slots are very crowded. For a more relaxed walk, book a late-morning or "
     "early-afternoon slot."),
    ("ruivo_sunrise", "sunrise", "PR1.2", "Sunrise at Pico Ruivo isn't possible: the first entry slot to Pico Ruivo is 08:00."),
    ("ruivo_sunrise_pr1", "sunrise", "PR1", "Sunrise at Pico Ruivo isn't possible: the first entry slot to Pico Ruivo is 08:00."),
    ("ruivo_refuge", "fees_booking", "PR1", "You can't stay overnight at the Pico Ruivo refuge."),
    ("areeiro_cafe", "trail", "PR1", "At Pico do Areeiro nothing is open before 08:00, when the café opens."),
    ("pr1_dogs", "fees_booking", "PR1", "Dogs are not allowed on PR1."),
    ("drones", "fees_booking", None, "You need a permit to fly a drone in any protected area in Madeira."),
    ("availability", "fees_booking", None, "Free places for a date are shown only on SIMplifica: check there before you go "
     "(https://simplifica.madeira.gov.pt/services/78-82-259). Levadinho can't see availability."),
    ("fanal_trees", "fees_booking", "PR13", "Fanal's trees are inside PR13 Fanal: there is no way to walk among them without "
     "a PR13 SIMplifica ticket."),
    # owner 2026-11-11, after "a partir de quelle heure les contrôles sur le pico to pico" got the slot times
    # in 5 languages: translated on the fly the model added "checks happen all day" (PL) / "no official time" (PT)
    ("ticket_checks", "fees_booking", None, {
        "en": "Ticket checks / controls (when, where, how often), whatever is asked about them: the whole reply is "
              "this and nothing before it: \"You need a valid SIMplifica ticket to walk any classified PR trail, "
              "whatever the time of day. The only exceptions are PR3, PR3.1 and PR4 (Funchal council) and PR23 (Caniço "
              "parish), which need no ticket. Book on SIMplifica before you set off.\" Say nothing about the checks themselves: not whether, when or "
              "where they happen.",
        "pt": "Fiscalização / controlo de bilhetes (a que horas, onde, com que frequência), seja qual for a pergunta: a "
              "resposta completa é esta, sem nada antes: «Precisa de um bilhete SIMplifica válido para percorrer "
              "qualquer percurso PR classificado, a qualquer hora do dia. As únicas exceções são o PR3, o PR3.1 e o PR4 "
              "(Câmara Municipal do Funchal) e o PR23 (Junta de Freguesia do Caniço), que não precisam de bilhete. "
              "Reserve no SIMplifica antes de sair.»",
        "fr": "Contrôles des billets (à quelle heure, où, à quelle fréquence), quelle que soit la question : toute la "
              "réponse est celle-ci, sans rien avant : « Il vous faut un billet SIMplifica valable pour marcher sur "
              "n'importe quel sentier PR classé, quelle que soit l'heure. Les seules exceptions sont PR3, PR3.1 et PR4 "
              "(mairie de Funchal) et PR23 (paroisse de Caniço), qui ne demandent pas de billet. Réservez sur "
              "SIMplifica avant de partir. »",
        "de": "Ticketkontrollen (wann, wo, wie oft), egal was gefragt wird: die ganze Antwort ist diese, nichts davor: "
              "„Für jeden klassifizierten PR-Wanderweg brauchen Sie ein gültiges SIMplifica-Ticket, egal zu welcher "
              "Tageszeit. Die einzigen Ausnahmen sind PR3, PR3.1 und PR4 (Stadt Funchal) sowie PR23 (Gemeinde Caniço): "
              "Dafür brauchen Sie kein Ticket. Buchen Sie auf SIMplifica, bevor Sie losgehen.“",
        "pl": "Kontrole biletów (o której godzinie, gdzie, jak często), o cokolwiek pytają: cała odpowiedź to poniższy "
              "tekst, bez niczego przed nim: „Na każdy sklasyfikowany szlak PR potrzebny jest ważny bilet SIMplifica, "
              "bez względu na porę dnia. Jedyne wyjątki to PR3, PR3.1 i PR4 (gmina Funchal) oraz PR23 (parafia "
              "Caniço), na które bilet nie jest potrzebny. Bilet należy zarezerwować w SIMplifica przed wyjściem na "
              "szlak.”"}),
    ("marocos", "fees_booking", None, "Levada dos Maroços (Machico) belongs to Machico council, not IFCN: it is not on "
     "SIMplifica and needs no ticket."),
    ("achada_ribeiro_frio", "getting_back", "PR1", "No bus runs from Achada do Teixeira to Ribeiro Frio: you need a transfer "
     "or a taxi (Táxis Santana +351 291 572 540)."),
    ("transfer_cancel", "transfer", None, "Transfers usually can't be cancelled: ask the company about cancellation before "
     "you buy."),
    ("guides", "transfer", None, "Levadinho doesn't arrange guides: ask your hotel reception, or look at the leaflets in "
     "your Airbnb or holiday rental."),
    ("bolt", "taxi", None, "For the mountains and trailheads (e.g. Pico do Areeiro before sunrise) don't count on Bolt: use "
     "standard taxis, e.g. Táxis Madeira +351 291 764 476."),
    ("dawn_to_bus", "bus", None, "Before the first buses (e.g. to the 06:00 Pico do Areeiro bus at the Teleférico stop): walk "
     "or take a taxi from the hotel; ask which hotel to say more."),
]

# Which walks SIMplifica actually sells (the free-walks page's rule; owner, 2026-10-22, after the bot told a
# visitor to book PR3 on SIMplifica). Served by fees_and_rules() with the fees_booking topic.
FEE_SCOPE_FACTS = [
    ("booking_scope", "fees_booking", None,
     "SIMplifica sells only the classified PR trails managed by IFCN. Trails managed by another body are NOT on "
     "SIMplifica and have no IFCN fee and nothing to book: PR3 and PR3.1 and PR4 (Funchal council) and PR23 (Caniço "
     "parish). Never tell a visitor to book these on SIMplifica. Non-classified levadas (for example Levada dos "
     "Tornos, Levada do Caniçal, Levada Nova) need no ticket at all.", "ifcn_fees_faq"),
    ("norte_pr17", "fees_booking", "PR17",
     "Levada do Norte is a non-classified levada and needs no ticket where it runs on its own — BUT one stretch is "
     "part of PR17 Caminho do Pináculo e Folhadal, an IFCN trail that needs a €4.50 SIMplifica ticket. Say both "
     "halves when asked whether Levada do Norte is free.", "ifcn_fees_faq"),
]
