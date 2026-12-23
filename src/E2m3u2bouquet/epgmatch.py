"""Find the satellite channel or the XMLTV id that belongs to an IPTV channel. Only clear matches are used, a wrong EPG
is worse than none.
"""
import os
import re
import unicodedata
import xml.etree.ElementTree as ET

QUALITY_UHD = re.compile(r'\b(?:UHD|4K|8K|2160p?)\b', re.IGNORECASE)
QUALITY_HD = re.compile(r'\b(?:F?HD|1080[pi]?|720p?)\b', re.IGNORECASE)
QUALITY_ANY = re.compile(r'\b(?:UHD|4K|8K|2160p?|F?HD|1080[pi]?|720p?|SD|576[pi]?|HEVC|H\.?26[45]|HDR(?:10)?|RAW)\b', re.IGNORECASE)
# also no part of the name, but only ignored for the comparison
NOISE = re.compile(r'\bHD\+|\b(?:3840p|\d\d ?fps|backup|vip|multi|[HL]Q)\b', re.IGNORECASE)

# spellings of the countries in the names of channels and groups
COUNTRY_NAMES = {
	'AL': 'AL ALB ALBANIA', 'AR': 'AR ARA ARAB ARABIC', 'AT': 'AT AUT AUSTRIA OESTERREICH ÖSTERREICH', 'AU': 'AU AUS AUSTRALIA',
	'BA': 'BA BIH BOSNIA', 'BE': 'BE BEL BELGIUM', 'BG': 'BG BUL BULGARIA', 'BR': 'BR BRA BRAZIL', 'CA': 'CA CAN CANADA',
	'CH': 'CH SUI SWISS SWITZERLAND SCHWEIZ', 'CZ': 'CZ CZE CZECH', 'DE': 'DE GER DEU GERMANY DEUTSCHLAND', 'DK': 'DK DEN DENMARK',
	'ES': 'ES ESP SPAIN', 'FI': 'FI FIN FINLAND', 'FR': 'FR FRA FRANCE', 'GR': 'GR GRE GREECE', 'HR': 'HR CRO CROATIA',
	'HU': 'HU HUN HUNGARY', 'IE': 'IE IRL IRELAND', 'IL': 'IL ISR ISRAEL', 'IN': 'IN IND INDIA', 'IT': 'IT ITA ITALY ITALIA',
	'LU': 'LU LUX LUXEMBOURG', 'MK': 'MK MKD MACEDONIA', 'MX': 'MX MEX MEXICO', 'NL': 'NL NED NETHERLANDS', 'NO': 'NO NOR NORWAY',
	'PL': 'PL POL POLAND POLSKA', 'PT': 'PT POR PORTUGAL', 'RO': 'RO ROU ROMANIA', 'RS': 'RS SRB SERBIA', 'RU': 'RU RUS RUSSIA',
	'SE': 'SE SWE SWEDEN', 'SI': 'SI SLO SLOVENIA', 'SK': 'SK SVK SLOVAKIA', 'TR': 'TR TUR TURKEY', 'UA': 'UA UKR UKRAINE',
	'UK': 'UK GB GBR EN ENG ENGLAND', 'US': 'US USA',
}
COUNTRIES = dict((name, code) for code, names in COUNTRY_NAMES.items() for name in names.split())
# countries whose channels are received with the language of the receiver, the others are the same as the language
LANGUAGE_COUNTRIES = {
	'cs': ('CZ', 'SK'), 'da': ('DK',), 'de': ('DE', 'AT', 'CH'), 'el': ('GR',), 'en': ('UK', 'IE'), 'fr': ('FR', 'BE', 'CH'),
	'nl': ('NL', 'BE'), 'sk': ('SK', 'CZ'), 'sl': ('SI',), 'sq': ('AL',), 'sr': ('RS',), 'sv': ('SE',), 'uk': ('UA',),
}

COUNTRY_START = re.compile(r'^[\W_]*([^\W\d_]{2,12})\s*(?:[^\w\s+&.\'-]|-\s)[\W_]*')
COUNTRY_END = re.compile(r'\s*[\[(|]\s*([^\W\d_]{2,12})\s*[\])|]\s*$')
FIRST_WORD = re.compile(r'^[\W_]*([^\W\d_]{2,12})\b')

# other names of the same channel
ALIASES = {
	'ard': 'daserste', 'ard1': 'daserste', 'arddaserste': 'daserste', 'pro7': 'prosieben', 'pro7maxx': 'prosiebenmaxx', 'pro7fun': 'prosiebenfun',
	'kabel1': 'kabeleins', 'kabel1doku': 'kabeleinsdoku', 'kabel1classics': 'kabeleinsclassics', 'rtl2': 'rtlzwei', 'rtlnitro': 'nitro',
	'orf1': 'orfeins', 'srf1': 'srfeins', 'srf2': 'srfzwei',
}

DOWNLOAD_LIMIT = 60 * 1024 * 1024  # unpacked size of the channel list at the start of an XMLTV file


def get_countries(setting=''):
	"""Countries of the setting, e.g. "DE, AT", without a setting the ones of the language of the receiver"""
	countries = [COUNTRIES.get(x, x) for x in re.split(r'\W+', setting.upper()) if x]
	if not countries:
		try:
			from Components.Language import language
			code = language.getLanguage()[:2].lower()
		except Exception:  # command line
			code = ''
		countries = LANGUAGE_COUNTRIES.get(code) or [COUNTRIES[code.upper()]] if code in LANGUAGE_COUNTRIES or code.upper() in COUNTRIES else []
	return tuple(countries)


def split_country(name, group=''):
	"""Return the country and the name without it, e.g. "DE: RTL" or "RTL (DE)" """
	for pattern in (COUNTRY_START, COUNTRY_END):
		match = pattern.search(name)
		if match and match.group(1).upper() in COUNTRIES:
			rest = (name[:match.start()] + name[match.end():]).strip()
			if rest:
				return COUNTRIES[match.group(1).upper()], rest
	country = ''
	match = FIRST_WORD.search(group)
	if match and match.group(1).isupper():
		country = COUNTRIES.get(match.group(1), '')
	if not country:
		country = next((COUNTRIES[x] for x in re.findall(r'[^\W\d_]{4,}', group.upper()) if x in COUNTRIES), '')
	match = re.match(r'[\W_]*([A-Z]{2,3})\s+(?=\w)', name)
	if country and match and COUNTRIES.get(match.group(1)) == country:  # "DE RTL" in the group "DE Entertainment"
		name = name[match.end():]
	return country, name


def get_quality(name):
	"""1 SD, 2 HD, 3 UHD"""
	return 3 if QUALITY_UHD.search(name) else 2 if QUALITY_HD.search(name) else 1


def remove_quality(name):
	"""Return the name without quality for the display"""
	name = re.sub(r'\[\W*\]|\(\W*\)', ' ', QUALITY_ANY.sub(' ', unicodedata.normalize('NFKC', name)))
	return ' '.join(name.split()).strip(' |-:')


def get_key(name):
	"""Return the name in a form that is the same for all spellings. The + stays: "RTL +1", "Canal+" """
	name = unicodedata.normalize('NFKC', name)
	name = QUALITY_ANY.sub(' ', NOISE.sub(' ', name)).lower().replace('ß', 'ss').replace('&', 'and')
	name = ''.join(x for x in unicodedata.normalize('NFKD', name) if x.isalnum() or x == '+')
	return ALIASES.get(name, name)


def _read_lines(path):
	try:
		with open(path, encoding='utf-8', errors='replace') as f:
			return f.read().splitlines()
	except OSError:
		return []


def read_service_names(path):
	"""Return the names of all services of a lamedb file (format 4 and 5), the key is the reference without type"""
	names = {}
	lines = _read_lines(os.path.join(path, 'lamedb')) or _read_lines(os.path.join(path, 'lamedb5'))

	def add(ids, name):
		try:
			sid, namespace, tsid, onid = (int(x, 16) for x in ids.split(':')[:4])
		except ValueError:
			return
		names['{:X}:{:X}:{:X}:{:X}'.format(sid, tsid, onid, namespace)] = ''.join(x for x in name if x.isprintable()).strip()

	if lines and '/5/' in lines[0]:
		for line in lines:
			match = re.match(r's:([^,]*),"([^"]*)"', line)
			if match:
				add(match.group(1), match.group(2))
	elif 'services' in lines:
		services = lines[lines.index('services') + 1:]
		for i in range(0, len(services) - 1, 3):
			if services[i] == 'end':
				break
			add(services[i], services[i + 1])
	return names


def read_dvb_channels(path):
	"""Return the TV channels of the bouquets of the user in their order: list with (name, reference)"""
	names = read_service_names(path)
	channels = []
	seen = set()

	def read_bouquet(fname):
		if fname in seen or 'suls_iptv_' in fname:
			return
		seen.add(fname)
		for line in _read_lines(os.path.join(path, fname)):
			if line.startswith('#DESCRIPTION') and channels and channels[-1][1] == last[0]:
				channels[-1] = (line[12:].strip(': ') or channels[-1][0], channels[-1][1])
				continue
			if not line.startswith('#SERVICE'):
				continue
			last[0] = None
			bouquet = re.search(r'FROM BOUQUET "([^"/]+)"', line)
			if bouquet:
				read_bouquet(bouquet.group(1))
				last[0] = None
				continue
			fields = line[8:].strip(': ').split(':')
			if len(fields) < 10 or fields[0] != '1' or fields[1] != '0' or ''.join(fields[10:11]).strip():
				continue  # markers, streams, files
			try:
				kind, sid, tsid, onid, namespace = (int(x, 16) for x in fields[2:7])
			except ValueError:
				continue
			if kind in (0x2, 0xA) or not sid or not namespace:  # radio
				continue
			reference = '1:0:{:X}:{:X}:{:X}:{:X}:{:X}:0:0:0'.format(kind, sid, tsid, onid, namespace)
			name = ''.join(fields[11:12]).strip() or names.get('{:X}:{:X}:{:X}:{:X}'.format(sid, tsid, onid, namespace), '')
			if reference not in seen:
				seen.add(reference)
				channels.append((name, reference))
				last[0] = reference

	last = [None]
	read_bouquet('bouquets.tv')
	return [x for x in channels if x[0]]


def get_dvb_index(channels):
	"""Return the best satellite channel for each name: HD, SD, UHD. UHD channels often have programmes of their own, they
	are also stored with their quality
	"""
	index = {}
	for name, reference in channels:
		key = get_key(name)
		quality = get_quality(name)
		if key and quality == 3:
			index.setdefault((key, quality), (quality, name, reference))
			quality = 0
		if key and (key not in index or quality > index[key][0]):
			index[key] = (quality, name, reference)
	return dict((key, value[1:]) for key, value in index.items())


def find_dvb_channel(name, group, index, countries):
	"""Return (name, reference) of the satellite channel with the same name, None if there is none"""
	country, name = split_country(name, group)
	if country and country not in countries:
		return None
	key = get_key(name)
	return index.get((key, get_quality(name))) or index.get(key)


def _unpack(chunks):
	"""Unpack a file (gz, xz or not packed) that is read in pieces"""
	import lzma
	import zlib
	decompress = None
	for chunk in chunks:
		if decompress is None and chunk:
			if chunk.startswith(b'\x1f\x8b'):
				decompress = zlib.decompressobj(47).decompress
			elif chunk.startswith(b'\xfd7zXZ'):
				decompress = lzma.LZMADecompressor().decompress
			else:
				decompress = bytes
		if chunk:
			yield decompress(chunk)


def read_xmltv_channels(chunks):
	"""Return the ids and names at the start of an XMLTV file: {id: [name, ..]}. The programmes are not read"""
	parser = ET.XMLPullParser(events=('start', 'end'))
	channels = {}
	size = 0
	for data in _unpack(chunks):
		size += len(data)
		parser.feed(data)
		for event, node in parser.read_events():
			if node.tag == 'programme':
				return channels
			if event == 'end' and node.tag == 'channel':
				if node.get('id'):
					channels[node.get('id')] = [x.text.strip() for x in node.findall('display-name') if x.text and x.text.strip()][:5]
				node.clear()
		if size > DOWNLOAD_LIMIT:
			break
	return channels


def _is_similar(name1, name2):
	"""Only one letter is different, missing or added"""
	if len(name1) > len(name2):
		name1, name2 = name2, name1
	if len(name2) - len(name1) > 1:
		return False
	i = 0
	while i < len(name1) and name1[i] == name2[i]:
		i += 1
	return name1[i + (len(name1) == len(name2)):] == name2[i + 1:]


def _get_digits(key):
	return re.sub(r'[^0-9+]', '', key)


class XmltvIndex:
	def __init__(self, channels, countries):
		self.ids = set(x.lower() for x in channels)
		self.countries = countries
		self.keys = {}  # name: [(id, country), ..]
		self.parts = {}  # start or end of the names, one of them is the same if one letter differs
		for channel_id, names in channels.items():
			start, dot, end = channel_id.rpartition('.')
			id_country = COUNTRIES.get(end.upper(), '') if dot else ''
			for name in names + ([start] if id_country else []):
				country, name = split_country(name)
				key = get_key(name)
				if key:
					entries = self.keys.setdefault(key, [])
					if channel_id not in (x[0] for x in entries):
						entries.append((channel_id, id_country or country))
		for key in self.keys:
			for part in ((0, key[:3]), (1, key[-3:])):
				self.parts.setdefault(part, []).append(key)

	def _select(self, key, country):
		entries = self.keys.get(key, [])
		if country:
			fitting = [x for x in entries if x[1] == country] or [x for x in entries if not x[1]]
		else:
			fitting = next((y for y in ([x for x in entries if x[1] == code] for code in self.countries) if y), None) or [x for x in entries if not x[1]]
		return fitting[0][0] if fitting else None

	def find(self, name, group=''):
		"""Return the id of the channel, None if no name is the same or nearly the same"""
		country, name = split_country(name, group)
		key = get_key(name)
		if not key:
			return None
		found = self._select(key, country)
		if found:
			return found
		if len(key) < 7:
			return None
		digits = _get_digits(key)
		similar = set(x for part in ((0, key[:3]), (1, key[-3:])) for x in self.parts.get(part, [])
					if _is_similar(key, x) and _get_digits(x) == digits)
		found = set(self._select(x, country) for x in similar) - {None}
		return found.pop() if len(found) == 1 else None


def get_suggestions(name, group, candidates, count=30):
	"""Sort candidates, a list of (name, value), by the similarity of the names"""
	def pairs(text):
		text = ' {} '.format(text)
		return set(text[i:i + 2] for i in range(len(text) - 1))

	wanted = pairs(get_key(split_country(name, group)[1]))
	rated = []
	for num, candidate in enumerate(candidates):
		other = pairs(get_key(split_country(candidate[0])[1]))
		rated.append((-len(wanted & other) / len(wanted | other), num, candidate))
	return [x[2] for x in sorted(rated, key=lambda x: x[:2])[:count]]
