"""Common words of English, French, Spanish and German (``core/early_check``).

The early check of a recent message of a user who forgot something marks the words of the
message that are not common words of these languages, and sends them, out of their sentences,
to its word check (`quotemem.core.early_check.marked_terms`). A Latin word is common when it, or
its stem before a regular ending, is one of `COMMON_WORDS` or of `FUNCTION_WORDS`. The words are
folded: lower case, without diacritics. A marked word is never a reason to show a message; a
common word is still read by the check of the whole message.
"""

from __future__ import annotations

from typing import Final

ENGLISH: Final = frozenset("""
able about above abroad absent absolutely absolutley absorb abstract abuse academic accelerate
accent accept access accident accompany accomplish accordion account accuracy accurate accuse
achieve achievement acid acknowledge acquire across act action active activism activist activity
actor actress actual actually adapt add addition additional address adjust admin administration
admire admission admit adopt adoption adult advance advanced advantage adventure advertise
advertising advice advocate affair affect affection afford afraid afternoon afterwards age agency
agenda agent aggressive ago agree agreement ah aha ahead aid aim ain't air aircraft airport alarm
album alcohol algebra algorithm algorithms alien align alike alive allergic allergy alliance allow
almond almost alone along alongside alpha already alright alter alternative although altitude
always amaze
amazing ambition ambitious american amid among amount amuse analysis analytics analyze ancestor
ancient
android angel anger angle angry angular animal anime ankle anniversary announce annoy annoying
annual
another answer anti antibiotic anxiety anxious anybody anyhow anymore anyone anything anytime
anyway
anywhere apache apart apartment api apis apologize app apparently appeal appear appetite applause
apple appliance application apply appointment appreciate approach appropriate approval approve
approximately april arc architect architecture area aren arena args argue argument arguments arise
arm
army
around arrange arrangement array arrest arrival arrive arrow art arthritis article artificial
artist artistic artwork asian aside ask asleep aspect aspirin assertion assertions assess asset
assignment assist assistant associate association assume assure asthma astronomy async ate
atmosphere attach attack attempt attend attention attic attire attitude attract attractive audience
audio audiobook august aunt auth authentication author automate autumn available avenue average
avoid
await awake award aware awareness away awesome awful awkward aws aww awww axiom axios axis azure
babe babel baby back backend background backup backyard bad badly bae bag baggage bake bakery
baking balance balcony ball ballet banana band bandage bandwidth bank bar barbecue bare bargain
baron
barrier
base baseball baseline basement bash basic basically basin basis basket basketball bat bath
bathroom battalion
battery
battle bay beach beam bean beans bear beard beat beaten beautiful beauty became because become bed
bedroom
beef beer beetle beg began begin beginning begun behave behavior behind belgian belief believe bell
belong
beloved
below belt bench benchmark bend beneath benefit bento berry beside besides best bestie bet beta
better between beyond bible bicycle bid big bike bill billion biology bird birth birthday biscuit
bit bite bits bitten bitter black blade blame blank blanket blast bled bleed blend bless blew blind
blink block blog blood bloom blossom blouse blow blown blue bluetooth board boat body boil bold
bomb bond bone bonfire bonsai bonus book bool boolean boom boost boot bootstrap border bored boring
born borrow boss bother bottle bottom bought bounce boundary bow bowl box boy boyfriend brain brake
branch branches brand brass brave bread break breakfast breakpoint breakpoints breath breathe bred
breed breeze brick bride bridge brief brigade bright brilliant bring bro broad broadcast brochure
broke broken brother brought brown browser brunch brush btw bubble bucket buddy budget buffet bug
build building built bulb bulgarian bull bullet bunch burden bureau burger burn burnout burnt burst
bury bus
business busy butter butterfly button buttons buy bye byebye cabin cabinet cable cache caching cafe
caffeine cage cake calcium calculate calculus calendar calf call callback calm calorie calories
came
camera camp campaign campfire camping campus canadian canal cancel cancer candidate candle candy
canoe
canvas cap capable capacity cape capital capsule captain capture car carbohydrate carbon carbs card
cardio care career careful carousel carpet carrot carry cartoon carve case cash casino cast castle
casual
cat catalog catch category cattle caught caulk cause caution cave cd ceiling celebrate celebration
celebrity cell center central century cereal ceremony cert certain certainly certificate certs
ceviche chain chair chalk challenge chamber champion chance change channel chaos chapel chapter
char
character charge charger charity charm chart charts chase chat chatbot cheap check checkout cheek
cheer cheers cheese chef chemical chemistry cherish chess chest chew chicken chief child childhood
children chile chili chill chinese chip chocolate choice choir cholesterol choose chop chorus chose
chosen
chrome church ci cigarette cinema circle citizen city civil claim clap clarify class classes
classic classical classmate clause clay clean clear clearly clever cli click client cliff climate
climb clinic clip clock clone close closed closet cloth clothes cloud club clue cluster coach coal
coast coat cocktail coconut code coding coffee coin cold collapse collar colleague collect
collection college colony color colour column columns comb combination combine come comedy comfort
comfortable comic command comment commercial commission commit commitment commits committee common
communicate community commute comp compact companion company compare comparison compete competitive
compile compiler complain complaint complete completely complex component components compose
composer comprehensive compromise computation computational compute computer concentrate concept
concern concert conclude conclusion concrete concurrency conda condition conduct conference confess
confidence confident config configuration configure confirm conflict confront confused congrats
congratulations congress congruence congruent connect connection cons conscious consequence
conservative consider considerable consist const constant construct construction consult consume
consumer contact contain container containers contemporary content contest context continue
contract contrast contribute control controller controllers convenient convention conversation
convince cook cookie cookies cool cooperate coordinate cope copy core corner corporate correct
corridor cors cos cosine cosplay cost costume cottage cotton couch could council counsel counseling
counselor count counter country county couple coupon courage course court courtesy cousin cover
coverage coworker cozy cpu crack craft crafts crane crash crawl crazy cream create creative
creativity creature credit crept crew crime crisis criteria critic critical criticism cron crop
cross crowd crown crucial crud cruel cruise crunchy crush crust cry crystal csrf css csv cuisine
cultivate cultural culture cup cupboard cupcake cure curiosity curious curly currency current curry
curtain curvature curve cushion custom customer customs cut cute cycle cycling dad daddy daily
dairy dam damage dance dancer dancing danger dangerous dare dark darling dashboard data database
dataframe dataset date datetime daughter dawn day dead deadline deaf deal dealt dear death debate
debt debug debugger debugging decade december decent decide decimal decision declare decline
decorate decrease decrypt dedicate deep def default defeat defence defend defense defensive define
definitely
definition
degree delay delete delicious delight deliver delta demand demon demonstrate dense dentist deny
department departure depend dependencies dependency deploy deployment deploys deposit deprecated
depression depth deputy derivative derive descend describe desert deserve design designs desire
desk desktop despair desperate despite dessert destination destroy detail detect detective
determine dev
develop developer development deviation device devops devote devtools diabetes diagnosed diagnosis
diagram dialogue diameter diamond diary dict dictionary did diesel diet dietary diff differ
difference
different difficult digital dignity dimension dining dinner diocese dip diploma direct direction
directly
director directories directory dirty disability disagree disappear disappointed disaster discipline
discount discover discrimination discuss discussion disease disguise dish display dispute distance
distant distinct distinguish distribute distribution district disturb div dive diverse diversity
divide divorce django do doc docker dockerfile docs doctor document does dog doggie doing doll
dollar dom domain domains domestic dominant don donate donation done donor door dosage dose dot
dotenv
double doubt dove download downtown dozen draft drag drain drama dramatic drank draw drawer drawing
drawn dream dreamt dress drew drift drill drink drive driven driver drop dropdown drove drown drug
drum drunk dry drywall dual dude due dug dull dump dunno duo durable during dust duty dynamic
dystopia
each
eager eagle ear early earn earring earth earthquake ease easier easily east easy eat eaten echo
ecology
economic economy edge edit edition editor educate education effect efficient effort egg eight
eighteen eighth eighty either elbow elder elderly elect election electric electricity electrolyte
electronic elegant element elephant elevator eleven eliminate elite else em emacs email emails
embarrass embarrassed embrace emerge emergency emoji emotion emotional emphasis empire employ
employee employer employment empower empty enable encounter encourage encrypt encryption end
endless endpoint endpoints endurance endure enemy energy engage engine engineer engineering enhance
enjoy enormous enough ensure enter enterprise entertain entertainment enthusiasm entire entrance
entry enum env envelope environment episode equal equality equation equipment era error escape
eslint especially essay essential establish estate estimate estimation ethnic euclidean european
evaluate
even evening event eventually ever every everybody everyday everyone everyone's everything
everywhere evidence evil evolution evolve ex exact exactly exam example exceed excel excellent
except exception exceptions excess exchange excited exciting exclude excuse executive exercise
exhaust
exhausted exhibit exhibition exist expand expansion expect expedition expensive experience
experiment expert expire expired expiry explain explode exploit explore explosion exponential
export expose exposure express extend extension extensions extensive extent external extra
extraordinary extreme extremely eye fab fabric face facebook facility fact factor factors factory
faculty fade fail failure fair fairy faith fake fall fallen false fam fame familiar family famous
fan fancy fantastic fantasy far fare farm fascinating fashion fast fastapi fat fatal fate father
faucet fault fav fave favor favorite favourite fear feast feature february fed federal federation
fee feed
feedback feel feeling fell felt female fence festival fetch fever fi fiance fiber fiction field
fields fierce fifteen fifth fifty fight figure file files fill film filter final finally finance
financial find fine finger finish fire firefox firm first fish fishing fit fitness five fix fixture
fixtures flag flame flash flask flat flavor fled flee flew flexbox flexible flight float flood
floor flooring flour flower flown flu fluid flung fly foam focus fog fold folder folders folk folks
follow fond food foot football forbade forecast forehead foreign forest forever forgave forget
forgive forgiven forgot forgotten fork form format former forms formula forsook fortune forty forum
forward foster fought found foundation fountain four fourteen fourth fraction fracture fragile
frame framework frameworks frankly fraud free freedom freeze frequency frequent fresh friday fridge
friend friendly friendship frighten frisbee frog front frontend frost froze frozen fruit frustrated
fry fuel fulfil fulfill full fullstack fully fun func function functions fund fundamental
fundraiser fundraising funeral funny fur furious furnace furniture furry futon future futuristic
gadget gain gal galaxy gallery gallon game gaming gamma gang gap garage garbage garden garlic gas
gate gather gauge gave gay gaze gcp gear gender gene general generally generate generation generous
genius
genre gentle genuine geodesic geography geometric geometry german gesture get ghost giant gift
giggle
gimme ginger ginseng girl girlfriend git github give given glad glance glass glimpse global glory
glove glow glue gnight go goal goat god goes going golang gold golden golf gone gonna good goodbye
goodnight gorgeous gosh gossip got gotta gotten govern government gpu grab grace grade graduate
graduation grain grammar grand granddaughter grandfather grandkids grandma grandmother grandpa
grandparent grandson grape graph graphql graphs grass grateful grave gravity great green greet grew
grid grief grill grin grip grocery gross ground group grow grown growth grpc guarantee guard guess
guest guidance guide guilty guitar gun guy guys gym habit habitat haha hahaha haiku hair half hall
hammer hand handle handler handlers handsome hang hangout happen happy harbor hard hardly hardware
harm harmony harsh harvest hash hashing hashtag hat hate haunt hazard head headache header headers
headline headphones headquarters heal health healthy heap hear hearabout heard heart heat heater
heaven heavy hectic hedge heel height held hell helm help helpful hence herb herbs here heritage
hero
hers herself hesitate hey hid hidden hide high highlight highway hike hiking hill himself hint hip
hire historic history hit hive hiya hmm hobby hockey hold hole holiday hollow holy home homemade
homework honest honestly honey honor hook hooks hop hope hopefully horizon horn horrible horror
horse
hospital host hostile hosting hot hotel hour house household housing html http https huge huh human
humble humid humor hun hundred hung hungarian hungry hunt hurry hurt husband hut hydration hydrogen
hygiene
hyped hyperbolic hypothesis ibuprofen ice icon ide idea ideal identical identify identity idiot idk
ignore ill illegal illness illusion illustrate image images imaginary imagine immediate immediately
immense
immigrant
immune impact imperfect imperial implement implication imply import important impose impossible
impress
impression impressive improve inaugural inbox incentive incident incline include including
inclusion
inclusive income incorporate increase incredible indeed independence independent index indexes
indexing indian indicate
indication individual indoor industry infant infection infinite infinity inflammation inflammatory
inflation influence inform information ingredient inhabitant initial initiative inject injure
injury inn inner innocent innovation input inquiry insect insert inside insight insist insole
insomnia inspect inspector inspiration inspire inspired instagram install installation instance
instances instant instead instinct institute institution instruct instruction instrument insulation
insulin insult insurance int intake integer integral integration intellectual intelligence
intelligent intend intense intensive intention interact interest interested interesting interface
interior intermediate internal international internet interpret intersect intersection interval
intervention
interview intimate intolerant introduce invasion invent invention invest investigate investment
invisible invitation invite involve iodine ios iphone iranian iron irony island isolate issue
italian item
itself
jacket jail january japanese jar jaw jazz jealous jeans jest jet jewel jewelry job jog jogging join
joint joints
joke journal journey joy json judge judo juice july jump june jungle junior jury justice justify
jwt k kafka karaoke karate kayak keep keepsake kept ketchup kettle key keyboard kick kid kiddo
kidney kids kill kimchi kimono kind kinda kindness kinds king kingdom kiss kit kitchen kitten knee
knelt knew knife knitting knock knot know knowledge known korean kotlin kubernetes kungfu kwargs
lab label
labor lack lactose ladder lady laid lake lamb lambda lamp land landscape lane language lap laptop
laravel large lasagna laser last late lately latency later latin latino latter laugh launch laundry
law
lawn
lawyer lay layer layout lazy lead leader leaf league leak lean leant leap leapt learn lease leash
least leather leave lecture led left leg legacy legal legend legislation leisure lemma lemme lemon
lend length lens lent lentils lesbian less lesson let letdown lets letter level lgbtq liberal
liberation
liberty libraries library license lick lid lie life lifespan lifestyle lifetime lift ligament light
like likely limb lime limit line linear linen link lint linter linting linux lion lip liquid list
listen
lit literally literature little live lively liver living load loaf loan lobby local localhost
locate location lock log logarithm logarithmic logger logging logic login logo logout logs lonely
long look loop loose lose loss lost lot lotion lots loud love lovely lover low loyal luck lucky
luggage
lump
lunch lung luxury lyrics mac machine mad made magazine magic magnesium magnet magnificent mahjong
mail main mainly maintain maintenance major majority make makes makeup making male mall mammal man
manage
manager manga mango manner mansion manual manufacture many map marathon march margin marine
maritime mark
markdown
marker
market marketing marriage married marry marshmallow masala mask mass massive master match matcha
mate material math matrix matter mattress maximal maximize maximum maybe mayor meadow meal mean
meaning meant meantime measure meat mechanic mechanism medal media median medical medication
medicine mediterranean medium meds meet meeting melody melon melt member meme memorial memories
memory men
mental
mention mentor
mentorship menu merchant mercy mere merge merit mess message met metadata metal meter method
methods metre metric metrics metro metropolitan mexican mhm microphone microservice microservices
microwave
middle
middleware
midnight might migraine migration migrations mild mile military milk million mind mine mineral mini
minimal minimize minimum minister minor minority minus minute miracle mirror misery misled miso
miss missile mission mist mistake mix mixture mm mobile mocha mock mocking mocks modal mode model
moderate modern modest modify module modules moist moisture mold mom moment mommy monday money
mongodb monitor monitoring monkey monster month monument mood moon moral morning mortgage mosquito
mostly motel mother motion motivate motivated motivation motor motorcycle mount mountain mouse
mouth move
movie much mud mug multi multiple mum mural murder muscle muscles museum mushroom music musical
musician
must mutex mutt mutual mvc mvvm myself mysql mystery myth naan nah naked name nap narrative narrow
nasty nation national native natural nature navbar navy near nearby nearly neat necessary neck
necklace
need needle negative negotiate neighbor neighborhood neighbour nephew nerve nervous nest net
netflix network neutral never nevertheless new newborn news newspaper next nginx nice niece night
nil nine nineteen ninety ninja nintendo ninth nite noble nobody nobody's nod node nodejs noise
nominate nomination none nonprofit noodle noodles noon nope normal north norwegian nose nostalgia
note
notebook nothing
notice notion nourish novel november now npm nuclear null number numeric numerical numerous nurse
nut nutrient nutrients nutrition oak oauth obey object objective obligation observe obstacle obtain
obvious obviously occasion occupation occupy occur ocean october odd odds offend offense offensive
offer office officer offline offspring often oh oil ok okay old olive omega omg once one ones
ongoing onion
online onto ooh oops open opening opera operate operation operational operator opinion opponent
opportunity
oppose opposite opposition optimal optimistic optimization optimize option oral orange orbit
orchestra order ordinary organ organization organize orientation origami origin original orm
orthogonal otherwise ours ourselves outcome outdoor outdoors outfit outline output outside
outstanding oval
oven overall overcame overcome overlook overseas overwhelm owe owl owner oxygen pace pack package
packages pad paella page pages paid pain paint painter painting pair pajama pal palace pale palm
pan
pancake
paneer panel panic paper parade parallel param parameter parameters params parent park parking
parliament part participant participate particle particular partly partner party pass passage
passenger passion passionate passport password past pasta pastry patch path patience patient patio
patrol
pattern pause pave pay payload pdf pea peace peaceful peak peanut pear peasant pedal pedestrian
peel
peeps peer pen penalty pencil peninsula penny pension people pepper per percent percentage
perception perfect
perform performance perhaps perimeter period perl permanent permission permit perpendicular persian
persist
person personal personality personally perspective persuade pet petition petrol phase phenomenon
phi philosophy phone photo photograph photographer photography php phrase physical physician
physics physiotherapy pi piano pic pick picnic pics picture pie piece pile pill pillow pills pilot
pin pine pink pint pioneer pip pipe pipeline pipelines pitch pity pizza place plain plan plane
planet
planning plant plastic plate platform play playdate player playlist plea plead pleasant please
pleased pleasure pledge plenty plot pls plug plugin plugins plumbing plunge plus pocket podcast
poem poet poetry point pointer pointers poison pokemon pole police policy polish polite political
poll pollution polygon polynomial pond pool poor pop popcorn popular population porch pork port
portion
portrait pose position positive possess possession possible possibly post poster postgres
postgresql postpone postulate pot potassium potato potential potluck pottery pound poverty powder
power powerful powershell practical practice practise praise pray prayer precious precise precision
predict prefer preference pregnancy pregnant premium preparation prepare prescription presence
present preserve president press pressure pretend prettier pretty prevail prevent previous prey
price pride priest primary prime primer prince princess principal principle print printer prior
priority prison privacy private privilege prize probability probably probe problem procedure
proceed process prod produce product production professional professor profile profiler profiling
profit profound program programme programming progress prohibit project prominent promise promote
promotion prompt pronounce proof proper properly property proportion proposal propose props pros
prospect prosper protagonist protect protein protest protocol protocols prototype proud prove
proverb provide province provision psyched psychology pub public publication publish pudding pull
pulse pump pumped punch punish pupil puppy purchase pure purple purpose pursue pursuit push put
puzzle pytest quadratic qualify quality quantity quarrel quarter queen queer queries query quest
question queue quick quickly quiet quit quite quiz quota quote quotient rabbit race racial racism
radar radical radio radius rage raid rail rails railway rain raise rally ramen ran random rang
range rank
rapid rare rarely raspberry rate rather ratio raw ray razor reach react read readme ready real
realistic reality realize really rear reason rebase rebel rebellion recall receipt receive recent
recently
reception recession recipe recipient recognition recognize recommend record recover recovery
recruit rectangle recycle red redis reduce redux refactor refactoring refer referee reference
reflect
reflection reform refresh refrigerator refugee refuse regard regex regime region regional register
regression regret regular regulation rehab rehearsal reign reject relate relation relationship
relative
relax relaxing release releases relevant reliable relief religion religious reluctant rely remain
remainder
remark remarkable remedy remember remind remote remove render rendering rent rental repair repeat
replace replacement reply repo report repos repository represent representative reputation request
requests require required requirement requirements requires rerender rescue research resemble
reservation reserve reset residence resident residing resign resilience resist resistance
resolution resolve
resonance
resort resource respect respective respond response responses responsibility responsible responsive
rest restaurant restful restore restrict result resume retail retain retire retreat retries retry
return reveal revenge revenue reverse review revolution reward rhythm rib ribbon rice rich rid
ridden riddle ride ridiculous rifle right rigid ring ripe rise risen risk risotto rival river road
robot rock rocket rod rode role roll rollout roman romance romanian romantic roof room roommate
root rope
rose
rotate rotation rotational rough round route router routes routine routing row rows royal rub
rubber ruby rude ruin rule rumor run rung running runtime rural rush russian rust sack sacred
sacrifice sad
saddle safari safe safety saga said sail sailor saint sake salad salary sale salmon salsa salt same
sample samurai sanction sand sandwich sang sank sass sat satellite satisfaction satisfy saturday
sauce sauna sausage save saw say scalar scale scan scandal scarce scared scary scatter scenario
scene
scent schedule scheduler schema schemas scholar scholarship school sci science scientific scientist
scifi scissors scope score scratch scream screen screw script scripts scss sculpture sdk sea seal
sealant search season seat second secret section secure security seed seek seem seen segment seize
seldom
select self selfie sell semi senate send senior sense sensible sensitive sent sentence separate
september sequence serbian serene serial series serious seriously servant serve server serverless
servers
service
session sessions set setback settle settlement seven seventeen seventh seventy several severe sew
sewing sewn shade shadow shake shaken shall shallow shame shape share shark sharp shave shed sheep
sheet shelf shell shelter shield shift shine ship shirt shiver shock shoe shone shook shoot shop
shopping shore short shortage shot shoulder shout show showed shower shown shrank shrink shut shy
sibling sick side sidebar siege sigh sight sigma sign signal significant signin signup silence silk
silly
silver similar simple simply sin since sincere sine sing singer single sink sip sir sister sit site
situation six sixteen sixth sixty size skateboard skeleton sketch skiing skill skin skull sky slave
sleep sleeve slept slice slid slide slides slightly slim slip slope slot slow slowly slung small
smart smartphone smell smelt smile smoke smooth snack snake snapshot snapshots sneaker sneeze snow
soak soap sob sober soccer social society sock soda sodium soft software soil solar sold soldier
sole
solid
solo solution solve somebody somebody's someday somehow someone something sometime sometimes
somewhat somewhere son sonata song soon sophisticated sore sorrow sorry sort sorta sorts sought
soul sound
soup sour source south sovereign soy space span spare spark speak speaker speakers spec special
specific specification spectacular spectator sped speech speed spell spelt spend spent sphere
spherical spice spices spicy spider spill spilt spin spine spirit spiritual split spoilt spoke
spoken sponsor spoon sport spot spouse sprain sprang spread spreadsheet spring sprinkle sprint spun
sql sqlite square squeeze ssh ssl stable stack stacktrace stadium staff stage staging stain stair
stake stall stamina stamp stance stand standalone standard stank star stare start starve stash
state statement station statistic statistics statue status stay steady steak steal steam steel
steep steer stem step stepmom stereo stew stick stiff still stimulate stir stock stoked stole
stolen stomach stone stood stool stop storage store storm story stove str straight strain strand
strange stranger strap strategy straw streak stream street strength stress stressed stressful
stretch stretching strict stride strike string strip strode stroke strong strove struck struct
structure struggle stub stubborn stuck student studio study stuff stumble stung stunk stupid style
styles subgenre subject subnet substance substitute subtle suburb succeed success successful suck
suddenly sudoku sue suffer sufficient sugar suggest suicide suit suite sum summary summer summit
sumo
sun
sunday sung
sunk sunny sunset super superior supervisor supper supplement supply support supportive suppose
supreme sure surely surf surface surfing surgeon surgery surplus surprise surprised surprising
surround survey survive sushi suspect suspend suspicious sustain svelte swallow swam swear sweat
sweater sweep sweet sweetie swell swept swift swim swimming swing switch sword swore sworn swung
symbol symmetric symmetry sympathy symptom symptoms sync syndrome syntax system table tables tablet
tackle taco tactic taekwondo tag tail tailor tailwind take taken tale talent talk tall tan tangent
tango
tank tap tape target tart task taste tasty tattoo taught tax taxi tbh tea teach teacher team
teammate tear
technical technique technology teen teenage teenager telephone telescope television tell temper
temperature template templates temple temporary tempt tempura ten tenant tend tender tendon tennis
tension tensor tent tenth tenure teriyaki term terminal terraform terrain terrible terrific
territory
terror test text textbook texture thank thanks theater theatre theft theirs theme themselves
theorem theory therapist therapy thermostat thesis theta thick thief thigh thin thing think third
thirsty thirteen thirty though thought thousand thread threading threads threat threaten three
threw thrill thrilled thrive throat through throughout throughput throw thrown thrust thumb thunder
thursday thx ticket tide tidy tie tiger tight tikka tiktok tile tiles till timber time timeout
timestamp
timezone timid tin tiny tip tired tissue title tls tobacco today toddler toe tofu together toggle
toilet token tokenizer tokens told tolerate tomato tomb toml tomorrow ton tone tongue tonight
tonite took tool tooltip tooth top topic topology torch tore torn tornado tortilla toss total
totally touch tough tour tourism tourist tournament tourney tow toward towards towel tower town toy
trace traceback track trade trademark tradition traditional traffic tragedy trail train training
tranquility transaction transfer transform transgender transition translate translation transmit
transparent transport trap trash travel tray treasure treat treatment treaty tree tremble trend
trial triangle tribe tribute trick trigger trigonometry trim trip triumph trod troop trophy
tropical trouble truck true truly trust truth try tsunami tsv tub tube tuesday tuition tumble tuna
tune
tunnel tuple turkey turn turtle tutor tutorial tutorials twelve twenty twice twin twist twitter two
tycoon type typescript typhoon typical ugh ugly uh ui ukrainian ultimate um umbrella unable
uncertain uncle
unconditional undefined undergo underline understand understanding understood undertake
unemployment unexpected unfair unfortunately uniform unify union unique unit unittest universal
universe university unless unlike unlock unsure until unusual update upgrade upload upon upset
upstairs
urban urge urgent url usage usb use used useful user username users usual usually utility ux vacant
vacation vaccine vague vain valid valley valuable value van vanish vapor var variable variables
variance variation variety various vary vase vast vector vegan vegetable vegetarian vehicle vein
vent venture venue venv verb verify versatile verse version versions vertex vertical vertices
vessel veteran via vibe vibes vibrant vibrate victim victory video view viewer viewport vigorous
village vim vinegar violate violence violent violin virtual virtue virus visa visible vision visit
visitor visual vital vitamin vitamins vite vivid vlog vocabulary voice volleyball volume voluntary
volunteer volunteering vote voyage vscode vue vulnerable waffle wage wagon waist wait wake walk
wall wallet wander wanna want war ward warehouse warm warn warrior wasabi wash waste watch water
wave wax way weak wealth weapon wear weather weave web webcam webpack website websocket websockets
wedding wednesday weed week weekday weekend weekly weigh weight weird welcome welfare well went
wept weren west wet whale whatever wheat wheel whenever whereas wherever whether whichever while
whilst
whip whisper whistle white whoa whoever whole whom whose wicked wide widget widgets widow width
wife wifi wild willing win wind window windows wine wing winner winter wipe wire wisdom wise wish
wit withdraw within without witness woah wok woke woken wolf woman womb women won wonder wonderful
wood
wooden woohoo wool word wore work worker workers workflow workout workplace workshop world worn
worried worry worse worship worst worth wound wow wrap wrist write writer writing written wrong
wrote xml xss y'all ya yall yaml yard yarn yawn yay yea yeah year yellow yen yep yesterday yet
yield yikes yml yoga young younger yours yourself yourselves youth youtube yuan yum yummy yup zen
zero zinc zone zoo zsh
""".split())
"""Common English words."""
FRENCH: Final = frozenset("""
achete acheter adore adorer aeroport aime aimer allee allees aller alles allez allons ami amie amis
an annee anniversaire ans aout appartement appele appeler appelle apprendre apprends appris argent
arrive arriver assez attend attendre attends attendu aujourd'hui aussi automne autre avion avril
bas basse bateau beau beaucoup beaux belle belles besoin bien bienvenue biere boire bois boit bon
bonjour
bonne bonnes bons bonsoir boulot bu bureau bus ca cadeau cafe calme ceci cela chaise chambre
chanson
chaque chat chaud chaude cher cherche chercher chere chez chien chocolat choisi chose choses ciel
cinema client collegue combien commence commencer comment comprend comprendre comprends compris
concert connais connait content contente copain copine cote courses court courte cousine croire
crois croit
cuisine debut decembre deja dejeuner demain dernier derniere dessert devez devoir devons difficile
dimanche diner dire dis disent disons dit dite dites dois doit doivent donne donner dormi dormir
dors dort douce doux drole dur dure eau ecole ecoute ecouter ecrire ecris ecrit emission encore
enfant enfants enfin ensuite entendu envie equipe etaient etais etait ete etiez etions eu facile
faire fais faisons fait faite faites faits famille fatigue fatiguee femme fete fevrier fille film
fils fin fini finie finir fois font foot fort forte frere froid froide fromage fruits gare gateau
genial
gens gentil gentille grand grande grandes grandi grands gros grosse habite habiter haut haute heure
heures heureuse heureux hier histoire hiver homme hopital ici idee important importante jamais
janvier jardin jeu jeudi jeune jeux joli jolie joue jouer jour journal jours juillet juin lait
legume
legumes lent lente libre lire lis lit livre long longue lu lundi lune magasin mai maintenant maison
malade maman mange mangee manger marche mardi mari mars match matin mauvais mauvaise medecin
meilleur mer merci mercredi mere met meteo metro mets mettre midi mieux minuit minute mis mise mois
monde montagne moto musee musique neige non nouveau nouvelle nouvelles novembre nuit octobre oeuf
oeufs
offert oiseau oui ouvert pain papa parc parce parle parler pars part parti partie partir passe
passee
passer pate pates patron pays pense penser perdu pere petit petit-dejeuner petite petites petits
peu
peut peut-etre peuvent peux pharmacie photo photos pire plage plaisir plein pleine pluie poisson
pomme possible poulet pourquoi pouvez pouvoir pouvons premier premiere prend prendre prends prenez
prennent prenons pret prete printemps pris prise probleme prochain prochaine projet quand quartier
question randonnee rapide regarde regarder rendez-vous rendu repas restaurant reste rester reunion
reussi rien riz rue sais sait salade salon salut samedi sante savent savez savoir savons sel
semaine septembre sera serai serait serie serons seront seul seule soeur soir soiree soleil sors
sort sorti sortie sortir soupe souvent sport sucre super sur sure sympa temps the theatre toujours
tous tout toute toutes train travail travaille travailler tres triste trop trouve trouver va
vacances vais vas vecu velo vendre vendredi vendu venez venir venons venu venue veulent veut veux
viande vie vieille viennent viens vient vieux ville vin vis vit vivre voient voila voir vois voit
voiture vont voulez vouloir voulons voyage voyez voyons vrai vraie vraiment vu vue weekend
""".split())
"""Common French words."""
SPANISH: Final = frozenset("""
abril abuela abuelo adios aeropuerto agosto agua ahora algo alli almuerzo alta alto amiga amigas
amigo amigos ano anos antes apartamento aprender aqui arroz autobus avion ayer azucar baja bajo
bano
barrio bastante bebe beber bebido bebo bicicleta bien bonita bonito buen buena buenas bueno buenos
buscar cada cafe caliente calle cama cancion cansada cansado cara carne caro carro casa cena
cerveza chica chico
chocolate cielo cine ciudad cliente coche cocina come comer comida comido como companera companero
comprado comprar concierto corta corto cosa cosas creer creo cuando cuanto cuarto cumpleanos da dar
decir demasiado deporte desayuno despues dia dias dice dicen dicho diciembre dificil digo dinero
divertida divertido domingo donde dormido dormir doy duermo dura duro empezar encanta enero enferma
enfermo ensalada entender entonces equipo era escribir escrito escuchar escuela esperar esposa
esposo esta estacion estado estamos estan estar facil familia farmacia febrero feliz fiesta fin
foto fotos fria frio frutas fue fuerte fui futbol gato genial gente gracias grande guapa guapo
gusta gustar habla hablar hablo hace hacemos hacen hacer hago hecho hermana hermano hija hijo hijos
hola hombre hora horas hospital hoy huevo huevos ido importante invierno ir jefe joven juego jueves
jugado jugar julio junio larga largo leche leer lenta lento libre libro lista listo llamado llamar
llega llegado llegar llego llena lleno lluvia luego lunes madre mala malas malo malos mama manana
manzana mar marido martes marzo mayo mayor medico mejor menor mercado mes mesa metro miercoles
mirar
montana
mucha muchas mucho muchos mujer mundo museo musica muy nada naranja nieve nino noche noches novia
noviembre
novio
nueva nuevo nunca octubre oficina otono otra otro padre pais pan papa parque partido paseo pasta
pastel pelicula pensar peor pequena pequeno periodico perro persona pescado pienso piso playa poco
podemos
poder
pollo porque posible postre prima primavera primera primero primo primos programa proximo proyecto
puede pueden puedo puerta puesto queremos querer queso quiere quieren quiero rapida rapido regalo
restaurante
reunion sabado sabe sabemos saber sal sala sale salgo salido salir salud se segura seguro semana
senora
septiembre ser serie si sido siempre silla simpatico sobrina sobrino sol sola solo sopa tambien
tardes te
teatro tenemos tener tengo tenido terminar tia tiempo tienda tiene tienen tio toda todas todavia
todo todos trabaja trabajado trabajar trabajo tranquila tranquilo triste ultimo va vacaciones vamos
van vas ve veces vecina vecino vemos vengo venido venir veo ver verano verdad verduras ves vez
viaje vida vieja viejo viene vienen viernes vino visto vive vivir vivo voy ya
""".split())
"""Common Spanish words."""
GERMAN: Final = frozenset("""
abend abendessen alle allein allem allen aller alles alt alte andere anderen antworten apfel
apotheke april arbeit arbeite arbeiten arbeitet arzt auch august auto backen bahn bahnhof berg
besprechung besser beste bier bin bist bitte bleiben brauchen brot bruder buch buro bus chef danach
danke dann denke denken denkt dezember dienstag ding dinge donnerstag dort draussen drinnen ei eier
eigentlich eis eltern ende erste esse essen etwas fahren fahrrad familie februar feier finde finden
findet fisch fleisch fliegen flughafen flugzeug foto fotos frage fragen frau freitag freund freunde
freundin fruhling fruhstuck fussball garten gearbeitet geben geburtstag gefahren geflogen gegangen
gegessen gehabt gehe gehen geht gekauft gekommen gelaufen geld gelebt gelernt gelesen gemacht
gemuse gern gerne gesagt geschenk geschichte geschlafen geschrieben gesehen gespielt gestern
gesundheit getrunken gewesen gewohnt geworden gibt glaube glauben glucklich gross grosse gut guten
habe haben hahnchen hallo hast hat haus helfen herbst heute hier himmel hinten horen hund idee
immer isst ist ja jahr jahre januar jede jeder jedes jetzt juli jung juni kaffee kann kase katze
kaufen
kind kinder kindern kino klein kleine kochen kollege kollegin komme kommen kommt konnen konzert
krank krankenhaus kuche kuchen kunde laden land laufen leben leider lernen lesen letzte leute liebe
lieben liebt lied links lust mache machen macht mai mal malen mama mann mannschaft marz meer milch
minute mittagessen mittwoch mochte mochten mogen monat montag morgen mude museum musik muss mussen
mutter nachbar nachbarin nachste nacht nachtisch naturlich neu neue nichts nie noch november nudeln
oben obst oft oktober oma onkel opa papa park party problem projekt rechts regen reis reise reisen
restaurant sache sage sagen sagt salat salz samstag schauen schlafe schlafen schlaft schnee
schokolade schon schone schoner schreiben schule schwester schwimmen sehe sehen sehr seid sendung
september serie sieht sind singen sohn sommer sonne sonntag spass spazieren spiel spielen sport
spreche sprechen spricht stadt stadtpark strand strasse stunde stunden suchen super suppe tag tante
tanzen tee theater tochter toll traurig trinke trinken trinkt tschuss ubermorgen unten urlaub vater
verstehen viel viele vielleicht vorgestern vorher vorne wahr wann war waren warten warum was wasser
wein weiss welt wenig wer werden wetter wie will winter wird wirklich wissen wo woche wochenende
wohnen wohnung wollen wurde zeit zeitung ziemlich zimmer zu zucker zug zusammen
""".split())
"""Common German words."""
COMMON_WORDS: Final = ENGLISH | FRENCH | SPANISH | GERMAN
"""Every word above."""
FUNCTION_WORDS: Final = frozenset("""
a aber about after again ai al all also am an and any are as at au auch auf aux avec avez avons
be been before bei being bien bin both but by c'est can can't ce ces cette con could dans das de
dein deine del dem den der des did die do does don't down du each ein eine einem einen einer el
ella elle elles ellos en er era es est esta estas este estos estoy et few for from good great ha
habe haben had han has hat have he hello her here here's hey hi him his how i i'm i've ich if
ihr il ils im in into is ist it it's its j'ai ja je just kein keine la las later le les let's lo
lol los ma mais may me mein meine mes mi might mine mis mit mon more most must muy my nach ne
nein nice nicht no noch non nos nosotros not nous o oder of off oh ohne ok okay on only ont onto
or other ou oui our out over own par para pas pero plus por pour que qui quien quoi sa same sans
schon se see sehr sein seine ses she should sie sin sind so some son sont soy su such suis sur
sus ta te tes than thank thanks that that's the their them then there these they this those to
ton too tu tus un unas und under une unos up us very vom von vous war was we were what when
where which who whom whose why will wir with without would wow y yeah yes yo you you're your zu
zum zur
""".split())
"""Short words of English, French, Spanish and German, written without diacritics."""
