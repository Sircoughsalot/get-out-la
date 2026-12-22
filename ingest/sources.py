"""Per-source configuration. Anything not listed here uses the generic JSON-LD adapter."""
SPECIFIC = {
    "thenewbev.com": dict(adapter="newbev", url="https://thenewbev.com/schedule/",
                          venue="New Beverly Cinema", area="Los Angeles"),
    "vistatheaterhollywood.com": dict(adapter="vista", url="https://www.vistatheaterhollywood.com/",
                          venue="Vista Theatre", area="Los Feliz",
                          address="4473 Sunset Drive, Los Angeles, CA 90027"),
    "largo-la.com": dict(adapter="largo", url="https://largo-la.com/", venue="Largo at the Coronet",
                          area="Los Angeles", address="366 N La Cienega Blvd, Los Angeles, CA"),
    # Single-venue sites whose structured data omits the city: the configured area fills ONLY a missing city.
    "vidiotsfoundation.org": dict(adapter="jsonld", url="https://vidiotsfoundation.org", venue="Vidiots", area="Los Angeles"),
    "fountaintheatre.com": dict(adapter="jsonld", url="https://www.fountaintheatre.com", venue="Fountain Theatre", area="Los Angeles"),
    "thewallis.org": dict(adapter="jsonld", url="https://thewallis.org", venue="The Wallis", area="Beverly Hills"),
    # restlessnites.com redirects to restless.net
    "restlessnites.com": dict(adapter="jsonld", url="https://restless.net/", budget=20),
    # thegroundlings.com redirects to groundlings.com
    # Atwater Village Theatre complex (3269 Casitas Ave) and other single-venue sites: area fills ONLY a missing city.
    "echotheatercompany.com": dict(adapter="jsonld", url="https://www.echotheatercompany.com", venue="Atwater Village Theatre", area="Los Angeles"),
    "estlosangeles.org": dict(adapter="jsonld", url="https://www.estlosangeles.org", venue="Atwater Village Theatre", area="Los Angeles"),
    "circlextheatre.org": dict(adapter="jsonld", url="https://www.circlextheatre.org", venue="Atwater Village Theatre", area="Los Angeles"),
    "iamatheatre.com": dict(adapter="jsonld", url="https://www.iamatheatre.com", venue="Atwater Village Theatre", area="Los Angeles"),
    "elportaltheatre.com": dict(adapter="jsonld", url="https://elportaltheatre.com", venue="El Portal Theatre", area="North Hollywood"),
    "chancetheater.com": dict(adapter="jsonld", url="https://chancetheater.com", venue="Chance Theater", area="Anaheim"),
    "promenadeplayhouse.com": dict(adapter="jsonld", url="https://www.promenadeplayhouse.com", venue="Promenade Playhouse", area="Santa Monica"),
    "santamonicaplayhouse.com": dict(adapter="jsonld", url="https://www.santamonicaplayhouse.com", venue="Santa Monica Playhouse", area="Santa Monica"),
    "thebroadwaterla.com": dict(adapter="jsonld", url="https://thebroadwaterla.com", venue="The Broadwater", area="Los Angeles"),
    "thegroundlings.com": dict(adapter="jsonld", url="https://groundlings.com/"),
    # Probe (Dec 19 2026): these three publish JSON-LD on their events pages. area fills ONLY a missing city.
    "fowler.ucla.edu": dict(adapter="jsonld", url="https://www.fowler.ucla.edu/events/", venue="Fowler Museum at UCLA", area="Los Angeles", budget=10),
    "descansogardens.org": dict(adapter="jsonld", url="https://www.descansogardens.org/events/", venue="Descanso Gardens", area="La Cañada Flintridge", budget=10),
    "lazoo.org": dict(adapter="jsonld", url="https://www.lazoo.org/events/", venue="Los Angeles Zoo", area="Los Angeles", budget=10),
    # Probe (Dec 2026) found ~150 JSON-LD events on /events but the home-page crawl reached none: start on the listing itself.
    "discoverlosangeles.com": dict(adapter="jsonld", url="https://www.discoverlosangeles.com/events", budget=12),
    # Probe + ingest report (Dec 22 2026): 8 itk.la events were dropped only because their JSON-LD location has a venue name but no city.
    # area fills ONLY a missing city; the venue name still comes from the event itself.
    "itk.la": dict(adapter="jsonld", url="https://itk.la", area="Los Angeles", budget=10),
    # ICS candidates go here once a real .ics URL is verified, e.g.:
    # "example.com": dict(adapter="ics", url="https://example.com/events.ics", venue="...", area="...",
    #                     category="Concerts & live music"),
}
SKIP = {
    "eventticketscenter.com": "National ticket reseller (resale prices, events nationwide); not a primary LA listing source.",
    "eventsynoptic.com": "Loaded live in the browser by assets/synoptic.js; excluded here to avoid duplicate rows.",
    "expositionpark.ca.gov": "Site answers HTTP 403 to automated readers (seen Dec 22 2026); not retrieved. Re-check later; never worked around.",
    "griffith-planetarium": "Permanent planetarium schedule lives in directory.json (astronomy); not a dated event feed.",
    "griffith-star-parties": "Handled client-side by assets/astronomy.js.",
    "starpartysl.com": "Handled client-side by assets/astronomy.js.",
    "starpartysl-news": "Handled client-side by assets/astronomy.js.",
    "laas-night-sky-network": "Handled client-side by assets/astronomy.js.",
    "griffithobservatory.org": "Handled client-side by assets/astronomy.js.",
}

# Pilot: bounded discovery on priority public calendars; existing adapters unchanged.
DISCOVERY = set("fowler.ucla.edu descansogardens.org lazoo.org discoverlosangeles.com timeout.com welikela.com laist.com laweekly.com dynastytypewriter.com calendar.dynastytypewriter.com ucbcomedy.com broadwayinhollywood.com centertheatregroup.org pasadenaplayhouse.org zombiejoes.com thenocturnetheatre.com geffenplayhouse.org thecomedystore.com thegroundlings.com troubadour.com hollywoodbowl.com laphil.com theroxy.com lagreektheatre.com dice.fm 19hz.info edmtrain.com insomniac.com secretmovieclub.com americancinematheque.com vidiotsfoundation.org itk.la restlessnites.com antaeus.org fountaintheatre.com scr.org packtheater.com thewallis.org traveltodayla.com todaytix.com drafthouse.com lacma.org getty.edu thebroad.org hammer.ucla.edu moca.org echotheatercompany.com estlosangeles.org circlextheatre.org celebrationtheatre.com iamatheatre.com iscla.org thebroadwaterla.com sacredfools.org elportaltheatre.com chancetheater.com promenadeplayhouse.com santamonicaplayhouse.com losangelesballet.org hollywoodfringe.org eclecticcompanytheatre.org cirqueberzerk.com theclownschool.com".split())
