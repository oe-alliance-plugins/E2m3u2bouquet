#!/usr/bin/env python3
"""Enigma2 IPTV m3u to bouquet parser

Copyright 2017 Dave Sully, Doug Mackay
Licensed under GNU GENERAL PUBLIC LICENSE version 3
"""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from collections import OrderedDict
from copy import copy
import hashlib
import io
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
from urllib.parse import parse_qs, quote, quote_plus, unquote, urlparse
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, unescape

from PIL import Image
import requests

try:
	from enigma import eDVBDB
except ImportError:
	eDVBDB = None

try:
	from . import _, epgmatch, log
except ImportError:  # started from the command line
	import epgmatch
	log = sys.stdout

	def _(text):
		return text

ENIGMAPATH = '/etc/enigma2/'
EPGIMPORTPATH = '/etc/epgimport/'
CFGPATH = os.path.join(ENIGMAPATH, 'e2m3u2bouquet/')
PICONSPATH = '/usr/share/enigma2/picon/'

PLACEHOLDER_SERVICE = '#SERVICE 1:832:d:0:0:0:0:0:0:0:'  # not displayed but counted for the channel numbers
MARKER = '#SERVICE 1:64:0:0:0:0:0:0:0:0:\n#DESCRIPTION {}\n'
BOUQUET_LINE = '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "{}" ORDER BY bouquet\n'
FAVOURITES_BOUQUET = 'userbouquet.suls_iptv_.favourites.tv'  # no provider name contains a dot

STREAM_URL = re.compile(r'(?:https?|rtmp|rtsp):')
VOD_M3U8 = re.compile(r'\.(?:mp4|mkv|avi)\.m3u8$', re.IGNORECASE)

myheaders = {
	'User-Agent': 'Mozilla/5.0 (Windows NT 6.1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/60.0.3112.113 Safari/537.36',
}

# seconds to connect and to wait for data: some providers need long to create the playlist
DOWNLOAD_TIMEOUT = (10, 120)
PICON_TIMEOUT = (5, 15)
PICON_THREADS = 8

# hours between two requests for new data of a provider
PROVIDER_UPDATE_HOURS = 6

# days a channel stays in the bouquet with the new channels, days a missing channel is remembered
NEW_CHANNEL_DAYS = 7
KNOWN_CHANNEL_DAYS = 30

# a playlist with less than this part of the channels of the last update is not used for some days
SHORT_PLAYLIST_RATIO = 0.3
SHORT_PLAYLIST_MIN = 50
SHORT_PLAYLIST_DAYS = 2

# files of a provider in the config folder
PROVIDER_CONFIG_FILES = ('-sort-override.xml', '-sort-current.xml', '-known-channels.json', '-state.json', '-epg-map.json', '-epg-channels.json')

# hours the list with the channels of the EPG is used before it is loaded again
EPG_CHANNELS_HOURS = 20

MAPPING_HELP = '''<!--
  E2m3u2bouquet Custom mapping file
  Rearrange bouquets or channels in the order you wish
  Disable bouquets or channels by setting enabled to "false"
  Map DVB EPG to IPTV by changing channel serviceRef attribute to match DVB service reference
  Map XML EPG to different feed by changing channel tvg-id attribute
  Rename this file as {}-sort-override.xml for changes to apply
-->
'''
MAPPING_SOURCES_EXAMPLE = '''    <!-- Example Config
    <group id="UK - Freeview (xz)">
      <url>http://www.xmltvepg.nl/rytecUK_Basic.xz</url>
    </group>
    -->
'''
CONFIG_HELP = '''<!--
  E2m3u2bouquet supplier config file
  Add as many suppliers as required
  this config file will be used and the relevant bouquets set up for all suppliers entered
  0 = No/False
  1 = Yes/True
  For elements with <![CDATA[]] enter value between empty brackets e.g. <![CDATA[mypassword]]>
-->'''


def uninstaller():
	"""Remove all bouquets and EPG sources of the plugin"""
	print('[e2m3u2b] removing the bouquets and EPG sources', file=log)
	for fname in os.listdir(ENIGMAPATH):
		if 'bouquet.suls_iptv_' in fname or 'bouquets.tv.bak' in fname:
			os.remove(os.path.join(ENIGMAPATH, fname))
	if os.path.isdir(EPGIMPORTPATH):
		for fname in os.listdir(EPGIMPORTPATH):
			if 'suls_iptv_' in fname:
				os.remove(os.path.join(EPGIMPORTPATH, fname))
	write_bouquet_index([line for line in read_bouquet_index() if '.suls_iptv_' not in line])
	# the next playlist may have any size
	if os.path.isdir(CFGPATH):
		for fname in os.listdir(CFGPATH):
			if fname.endswith('-state.json'):
				os.remove(os.path.join(CFGPATH, fname))


def debug(*args):
	"""Print details if the debug mode is on, never addresses or logins"""
	if Status.debug:
		print('[e2m3u2b]', *args, file=log)


def write_file(path, text):
	"""Replace a file in one step, it is never half written after a power failure"""
	with open(path + '.new', 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
		f.write(text)
		f.flush()
		os.fsync(f.fileno())
	os.replace(path + '.new', path)


def read_json(path, default=None):
	"""Return the dict of a json file, default if there is none"""
	try:
		with open(path, encoding='utf-8') as f:
			data = json.load(f)
	except (OSError, ValueError):
		return default
	return data if isinstance(data, dict) else default


def read_bouquet_index():
	"""Return the lines of bouquets.tv"""
	try:
		with open(os.path.join(ENIGMAPATH, 'bouquets.tv'), encoding='utf-8', errors='surrogateescape') as f:
			return f.readlines()
	except FileNotFoundError:
		return []


def write_bouquet_index(lines):
	"""Write bouquets.tv if it has changed and keep the previous one as bouquets.tv.bak"""
	old_lines = read_bouquet_index()
	if lines != old_lines:
		path = os.path.join(ENIGMAPATH, 'bouquets.tv')
		if old_lines:
			write_file(path + '.bak', ''.join(old_lines))
		write_file(path, ''.join(lines))


def get_provider_names():
	"""Names of all providers of the config file as they are used in file names"""
	config = Config()
	config.read_config()
	return [x.get_file_name() for x in config.providers.values()]


def is_provider_bouquet(text, name, names):
	"""Is this the file name or the index line of a bouquet of the provider? "Sky" and "Sky 2" start the same"""
	_start, found, rest = text.partition('bouquet.suls_iptv_')  # userbouquet or subbouquet
	return bool(found) and rest.startswith(name + '_') and not any(
		len(other) > len(name) and other.startswith(name + '_') and rest.startswith(other + '_') for other in names)


def _get_provider_epg_files(name, names):
	"""Files of a provider for the EPG-Importer"""
	if not os.path.isdir(EPGIMPORTPATH):
		return []
	others = tuple('suls_iptv_{}{}'.format(other, end) for other in names if len(other) > len(name) for end in ('.', '_'))
	start = 'suls_iptv_{}'.format(name)
	return [fname for fname in os.listdir(EPGIMPORTPATH) if fname in (start + '_channels.xml', start + '.sources.xml')
			or fname.startswith(start + '_-_') and not fname.startswith(others)]


def remove_provider_files(name):
	"""Remove the bouquets and the EPG sources of a provider, name as used in file names. The override file is kept"""
	names = get_provider_names()
	write_bouquet_index([line for line in read_bouquet_index() if not is_provider_bouquet(line, name, names)])
	for fname in os.listdir(ENIGMAPATH):
		if is_provider_bouquet(fname, name, names):
			os.remove(os.path.join(ENIGMAPATH, fname))
	for fname in _get_provider_epg_files(name, names):
		os.remove(os.path.join(EPGIMPORTPATH, fname))
	for end in ('-known-channels.json', '-state.json', '-epg-channels.json'):
		if os.path.isfile(os.path.join(CFGPATH, name + end)):
			os.remove(os.path.join(CFGPATH, name + end))


def rename_provider_files(old, new):
	"""Rename the bouquets, EPG sources and settings of a provider, names as used in file names"""
	if old == new:
		return
	names = get_provider_names()
	for end in PROVIDER_CONFIG_FILES:
		source, target = (os.path.join(CFGPATH, name + end) for name in (old, new))
		if os.path.isfile(source) and not os.path.exists(target):
			os.rename(source, target)

	bouquets = {}
	for fname in os.listdir(ENIGMAPATH):
		if is_provider_bouquet(fname, old, names):
			bouquets[fname] = fname.replace('suls_iptv_' + old, 'suls_iptv_' + new, 1)
	if any(os.path.exists(os.path.join(ENIGMAPATH, fname)) for fname in bouquets.values()):
		remove_provider_files(old)  # there are already bouquets with the new name
		return

	def rename_links(line):
		if is_provider_bouquet(line, old, names):
			return line.replace('bouquet.suls_iptv_' + old, 'bouquet.suls_iptv_' + new, 1)
		return line

	# first the new files, then the index, then remove the old files: the index always fits
	for source, target in bouquets.items():
		with open(os.path.join(ENIGMAPATH, source), encoding='utf-8', errors='surrogateescape') as f:
			write_file(os.path.join(ENIGMAPATH, target), ''.join(rename_links(line) for line in f))
	write_bouquet_index([rename_links(line) for line in read_bouquet_index()])
	for source in bouquets:
		os.remove(os.path.join(ENIGMAPATH, source))
	for fname in _get_provider_epg_files(old, names):
		with open(os.path.join(EPGIMPORTPATH, fname), encoding='utf-8') as f:
			text = f.read()
		write_file(os.path.join(EPGIMPORTPATH, fname.replace('suls_iptv_' + old, 'suls_iptv_' + new, 1)),
				text.replace('suls_iptv_{}_channels.xml'.format(old), 'suls_iptv_{}_channels.xml'.format(new)))
		os.remove(os.path.join(EPGIMPORTPATH, fname))


def get_category_title(cat, category_options):
	"""Return the title of the override file if there is one"""
	return category_options.get(cat, {}).get('nameOverride') or cat


def get_service_title(channel):
	"""Return the title of the override file, else the shortened name, else the name of the playlist"""
	return channel.get('nameOverride') or channel.get('title') or channel['stream-name']


def is_placeholder(channel):
	"""Is this an empty entry of the override file?"""
	return channel['stream-name'].startswith('placeholder_')


def reload_bouquets():
	if eDVBDB:
		eDVBDB.getInstance().reloadBouquets()
	else:  # command line
		try:
			requests.get('http://127.0.0.1/web/servicelistreload?mode=2', timeout=10)
		except requests.RequestException as e:
			print('[e2m3u2b] unable to reload the bouquets: ', type(e).__name__, file=log)


def to_int(value, default=0):
	try:
		return int(value)
	except (TypeError, ValueError):
		return default


def get_local_path(url):
	"""Return the path of a playlist on the receiver, None for an address on the web"""
	if url.startswith('file://'):
		return unquote(url[7:])
	return url if url.startswith('/') else None


def get_stream_account(url):
	"""Return server, login and number of the channel if this is a live stream of an Xtream Codes server, else None"""
	parsed = urlparse(url.partition('#')[0])
	parts = [part for part in parsed.path.split('/') if part]
	if parsed.scheme not in ('http', 'https') or len(parts) < 3:
		return None
	username, password, stream = parts[-3:]
	prefix = parts[:-3]
	if any(part in ('movie', 'series', 'timeshift') for part in prefix):
		return None
	if prefix and prefix[-1] == 'live':
		prefix.pop()
	stream_id = stream.partition('.')[0]
	if not stream_id.isdigit():
		return None
	return {'server': '/'.join(['{}://{}'.format(parsed.scheme, parsed.netloc)] + prefix),
			'username': unquote(username), 'password': unquote(password), 'stream_id': stream_id}


def open_playlist(path):
	"""Open a playlist as text, it can be packed with gzip, xz or zip"""
	with open(path, 'rb') as f:
		magic = f.read(6)
	if magic.startswith(b'\x1f\x8b'):
		import gzip
		stream = gzip.open(path)
	elif magic == b'\xfd7zXZ\x00':
		import lzma
		stream = lzma.open(path)
	elif magic.startswith(b'PK\x03\x04'):
		import zipfile
		with zipfile.ZipFile(path) as archive:
			names = [name for name in archive.namelist() if not name.endswith('/')]
			names.sort(key=lambda name: not name.lower().endswith(('.m3u', '.m3u8')))
			stream = archive.open(names[0])
	else:
		stream = open(path, 'rb')
	# skip a BOM and drop bytes that are not valid utf-8 instead of failing on them
	return io.TextIOWrapper(stream, encoding='utf-8-sig', errors='ignore')


def xml_escape(string):
	"""Escape a text for xml, control characters are not allowed there"""
	return escape(re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f]', '', string), {'"': '&quot;', "'": "&apos;"})


def xml_comment(string):
	"""Can't have -- in xml comments"""
	return '<!-- {} -->'.format(xml_escape(string).replace('--', '- - '))


def cdata(string):
	return '<![CDATA[{}]]>'.format(re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f]', '', string).replace(']]>', ']]]]><![CDATA[>'))


def xml_unescape(string):
	"""Some playlists contain names and links that are already escaped for xml"""
	return unescape(string, {'&quot;': '"', '&apos;': "'", '&#39;': "'"})


def get_safe_filename(filename, fallback=''):
	"""Convert filename to safe filename
	"""
	name = filename.replace(" ", "_").replace("/", "_")
	name = unicodedata.normalize('NFKD', name).encode('ASCII', 'ignore').decode()
	return re.sub('[^a-z0-9-_]', '', name.lower()) or fallback


class Status:
	is_running = False
	debug = False
	message = ''
	warnings = []  # of the last update


class ProviderConfig:
	def __init__(self):
		self.name = ''
		self.num = 0
		self.enabled = False
		self.settings_level = ''
		self.m3u_url = ''
		self.epg_url = ''
		self.username = ''
		self.password = ''
		self.provider_update_url = ''
		self.provider_hide_urls = False
		self.iptv_types = False
		self.streamtype_tv = ''
		self.streamtype_vod = ''
		self.multi_vod = False
		self.all_bouquet = False
		self.picons = False
		self.icon_path = ''
		self.sref_override = False
		self.bouquet_url = ''
		self.bouquet_download = False
		self.bouquet_top = False
		self.epg_offset = 0
		self.xtream_api = False
		self.bouquet_folder = False
		self.new_bouquet = False
		self.remove_duplicates = False
		self.quality_filter = ''
		self.exclude_regex = ''
		self.dvb_epg = False
		self.epg_match = False
		self.epg_countries = ''
		self.clean_names = ''
		self.name_rules = ''
		self.last_provider_update = 0

	def get_file_name(self):
		"""Name of the provider as it is used in file names"""
		return get_safe_filename(self.name, 'provider{}'.format(self.num))


class Provider:
	def __init__(self, config):
		self._panel_bouquet = {}
		self._m3u_file = None
		self._m3u_is_temp = False
		self._playlist_epg_urls = []
		self._category_order = []
		self._category_options = {}
		self._dictchannels = OrderedDict()
		self._xmltv_sources_list = {}
		self._bouquet_files = set()
		self._mapping = None
		self.accept_short_playlist = False
		self.config = config

	def _download_picon_file(self, channel):
		logo_url = channel['tvg-logo']
		if not logo_url:
			return
		if not logo_url.startswith('http'):
			logo_url = 'http://{}'.format(logo_url)
		path = os.path.join(self.config.icon_path, self._get_picon_name(channel))
		# .None: marker of a failed download, it is not tried again
		if any(os.path.isfile(path + ext) for ext in ('.png', '.None', '')):
			return
		try:
			r = requests.get(logo_url, headers=myheaders, timeout=PICON_TIMEOUT)
			if r.status_code != 200:  # the type is checked below, some servers do not send the right one
				raise ValueError('no image')
			with open(path, 'wb') as f:
				f.write(r.content)
		except Exception as e:
			debug('unable to download the picon: ', os.path.basename(path), type(e).__name__)
			open(path + '.None', 'a').close()
			return
		self._picon_post_processing(path)

	def _picon_post_processing(self, path):
		"""Convert the downloaded image to png if necessary and add the extension"""
		try:
			with Image.open(path) as image:
				is_png = image.format == 'PNG'
				if not is_png:
					# png has no CMYK, e.g. of a jpg
					(image if image.mode in ('1', 'L', 'LA', 'P', 'RGB', 'RGBA') else image.convert('RGB')).save(path + '.png', 'PNG')
			if is_png:
				os.rename(path, path + '.png')
			else:
				os.remove(path)
		except Exception as e:
			debug('unable to convert the picon: ', os.path.basename(path), type(e).__name__)
			for fname in (path, path + '.png'):
				if os.path.isfile(fname):
					os.remove(fname)
			open(path + '.None', 'a').close()

	def _get_picon_name(self, channel):
		"""Convert the service name to a Picon Service Name"""
		name = unicodedata.normalize('NFKD', get_service_title(channel)).encode('ASCII', 'ignore').decode()
		name = re.sub(r'\W', '', name.replace('&', 'and').replace('+', 'plus').replace('*', 'star').lower())
		# use SRP instead of SNP if name can't be used
		return name or channel['serviceRef'].replace(':', '_').upper()

	@staticmethod
	def _new_service():
		return {'tvg-id': '', 'tvg-logo': '', 'group-title': '', 'stream-name': '', 'category_type': 'live',
				'stream-url': '', 'enabled': True, 'nameOverride': '', 'categoryOverride': '', 'serviceRef': ''}

	def _set_streamtypes_vodcats(self, service_dict):
		"""Set the stream type and the group of movies"""
		path = urlparse(service_dict['stream-url']).path
		# movies can also be streamed with HLS, e.g. 2345.mp4.m3u8
		is_live = path.endswith(('ts', '.m3u8')) and not VOD_M3U8.search(path) or not os.path.splitext(path)[1]
		if not is_live:
			service_dict['group-title'] = 'VOD - {}'.format(service_dict['group-title'])
			service_dict['tvg-logo'] = ''  # there are no picons for movies, playlists can have more than 100000 of them
		self._set_stream_type(service_dict, not is_live)

	def _set_stream_type(self, service_dict, is_vod):
		if is_vod:
			service_dict['category_type'] = 'vod'
			service_dict['stream-type'] = str(self.config.streamtype_vod or '4097')
		else:
			service_dict['stream-type'] = str(self.config.streamtype_tv or ('4097' if self.config.iptv_types else '1'))

	def _is_live(self, cat):
		return self._category_options.get(cat, {}).get('type', 'live') == 'live'

	def _is_enabled(self, cat):
		"""Is this bouquet enabled? VOD is the option for all bouquets with movies"""
		return all(self._category_options.get(x, {}).get('enabled', True) for x in ([cat] if self._is_live(cat) else [cat, 'VOD']))

	def _get_mapping(self):
		"""Return the content of the override file, an empty element if there is none"""
		if self._mapping is None:
			self._mapping = ET.Element('mapping')
			mapping_file = self._get_mapping_file()
			if mapping_file:
				try:
					self._mapping = ET.parse(mapping_file).getroot()
				except (OSError, ET.ParseError) as e:
					self._add_warning(_('the override file is damaged and is not used'))
					print('[e2m3u2b] override file: ', e, file=log)
		return self._mapping

	def _parse_map_bouquet_xml(self):
		"""Read the bouquets of the override file, return their order"""
		category_order = []
		for node in self._get_mapping().iter('category'):
			category = node.get('name')
			if not category:
				continue
			options = {'nameOverride': node.get('nameOverride', ''), 'enabled': node.get('enabled', 'true') == 'true', 'override': True}
			if node.get('customCategory') == 'true':
				options['customCategory'] = True
				self._dictchannels.setdefault(category, [])
			self._category_options[category] = options
			category_order.append(category)
		return category_order

	def _set_category_type(self):
		"""Set the type of the bouquets (live or vod), it is the one of the first channel"""
		for cat in self._category_order:
			channels = self._dictchannels.get(cat)
			if channels or cat == 'VOD':
				options = self._category_options.setdefault(cat, {'nameOverride': '', 'enabled': True, 'customCategory': False})
				if cat != 'VOD':
					options['type'] = channels[0].get('category_type', 'live')

	def _parse_map_channels_xml(self):
		"""Sort, move and change the channels as in the override file"""
		nodes = list(self._get_mapping().iter('channel'))
		if not nodes:  # only bouquets, e.g. from the selection screen
			return
		self._update_status(_('Applying the override file...'))
		self._sort_channels(nodes)

		by_name = {}

		def find(category, name):
			if category not in by_name:
				by_name[category] = {}
				for x in self._dictchannels.get(category, []):
					by_name[category].setdefault(x['stream-name'], x)
			return by_name[category].get(name)

		for node in nodes:
			x = find(node.get('categoryOverride'), node.get('name')) or find(node.get('category'), node.get('name'))
			if not x or is_placeholder(x):
				continue
			if node.get('enabled') == 'false':
				x['enabled'] = False
			x['nameOverride'] = node.get('nameOverride', '')
			x['categoryOverride'] = node.get('categoryOverride', '')
			tvg_id = node.get('tvg-id', x['tvg-id'])
			x['tvg-id-override'] = tvg_id != x['tvg-id']
			x['tvg-id'] = tvg_id
			if node.get('serviceRef') and self.config.sref_override:
				x['serviceRef'] = node.get('serviceRef')
				x['serviceRefOverride'] = True
			# streamUrl is no longer written to the file but still used
			x['stream-url'] = '' if node.get('clearStreamUrl') == 'true' else node.get('streamUrl', x['stream-url'])

	def _sort_channels(self, nodes):
		"""Move the channels to the bouquets of the override file and sort them, new channels are at the end"""
		ordered = {}
		moved = {}
		for node in nodes:
			ordered.setdefault(node.get('category'), []).append(node)
			if node.get('categoryOverride'):
				moved.setdefault(node.get('categoryOverride'), []).append(node)
		placeholders = 0
		for cat, channels in self._dictchannels.items():
			if not self._is_live(cat):
				continue
			for node in moved.get(cat, []):
				source = self._dictchannels.get(node.get('category'), [])
				index = next((num for num, x in enumerate(source) if x['stream-name'] == node.get('name')), None)
				if index is not None:
					channels.append(source.pop(index))
			order = {}
			for node in ordered.get(cat, []):
				name = node.get('name')
				if name == 'placeholder':  # they need a unique name
					name = 'placeholder_{}'.format(placeholders)
					placeholders += 1
					channels.append({'stream-name': name})
				order.setdefault(name, len(order))
			for x in channels:
				order.setdefault(x['stream-name'], len(order))
			channels.sort(key=lambda x: order[x['stream-name']])

	def _get_mapping_file(self):
		fname = self._get_safe_provider_filename() + '-sort-override.xml'
		return next((path for path in (os.path.join(CFGPATH, fname), os.path.join(os.getcwd(), fname)) if os.path.isfile(path)), None)

	def _save_bouquet_entry(self, f, channel):
		"""Add service to bouquet file"""
		if is_placeholder(channel):
			f.write('{}\n'.format(PLACEHOLDER_SERVICE))
			return
		title = get_service_title(channel)
		url = channel['stream-url']
		if url and channel.get('http-headers') and '#' not in url:
			url = '{}#{}'.format(url, channel['http-headers'])
		f.write('#SERVICE {}:{}:{}\n#DESCRIPTION {}\n'.format(channel['serviceRef'], quote(url), title, title))

	def _write_channels(self, f, channels, count):
		"""Write the enabled channels and fill up with empty entries: the numbers of the next bouquet start with a full
		hundred. count is the number of entries that are already written, the new one is returned
		"""
		for x in channels:
			if x.get('enabled') or is_placeholder(x):
				self._save_bouquet_entry(f, x)
				count += 1
		padding = -count % 100
		f.write('{}\n'.format(PLACEHOLDER_SERVICE) * padding)
		return count + padding

	def _get_bouquet_filename(self, cat_filename):
		# enigma2 adds each userbouquet file to the main list, bouquets inside of another one need this name
		kind = 'subbouquet' if self.config.bouquet_folder and cat_filename else 'userbouquet'
		return '{}.suls_iptv_{}_{}.tv'.format(kind, self._get_safe_provider_filename(), cat_filename)

	def _get_bouquet_index_name(self, cat_filename):
		return BOUQUET_LINE.format(self._get_bouquet_filename(cat_filename))

	def _save_bouquet_index_entries(self, iptv_bouquets):
		"""Add to the main bouquets.tv file"""
		if iptv_bouquets:
			current_bouquets = self._get_current_bouquet_indexes()
			bouquets = iptv_bouquets + current_bouquets if self.config.bouquet_top else current_bouquets + iptv_bouquets
			name = next((line for line in read_bouquet_index() if line.startswith('#NAME')), '#NAME Bouquets (TV)\n')
			write_bouquet_index([name] + bouquets)

	def _get_current_bouquet_indexes(self):
		"""Get all the bouquet indexes except this provider"""
		name = self._get_safe_provider_filename()
		names = get_provider_names()
		return [line if line.endswith('\n') else line + '\n' for line in read_bouquet_index()
				if not line.startswith('#NAME') and not is_provider_bouquet(line, name, names)]

	def _open_bouquet(self, cat_filename, title):
		"""Create a bouquet file and remember that it is in use"""
		fname = self._get_bouquet_filename(cat_filename)
		self._bouquet_files.add(fname)
		f = open(os.path.join(ENIGMAPATH, fname), 'w', encoding='utf-8')
		f.write('#NAME {}\n'.format(title))
		return f

	def _create_all_bouquet(self):
		"""Create the bouquet with all live channels"""
		cat_filename = get_safe_filename('{} All Channels'.format(self._get_safe_provider_filename()))
		with self._open_bouquet(cat_filename, '{} - {}'.format(self.config.name, _('All channels'))) as f:
			f.write('{}\n'.format(PLACEHOLDER_SERVICE) * 100)
			count = 1
			for cat in self._category_order:
				if cat in self._dictchannels and self._is_live(cat) and self._is_enabled(cat):
					f.write(MARKER.format(get_category_title(cat, self._category_options)))
					count = self._write_channels(f, self._dictchannels[cat], count)
		return cat_filename

	def _remove_old_bouquets(self):
		"""Remove the bouquets of earlier updates that no longer exist"""
		name = self._get_safe_provider_filename()
		names = get_provider_names()
		for fname in os.listdir(ENIGMAPATH):
			if is_provider_bouquet(fname, name, names) and fname not in self._bouquet_files:
				os.remove(os.path.join(ENIGMAPATH, fname))

	def _get_epg_feeds(self):
		"""Addresses of the EPG: the setting, else the ones of the playlist"""
		if self.config.epg_url:
			return [self.config.epg_url]
		if self._playlist_epg_urls:
			return self._playlist_epg_urls
		account = self._get_xtream_account()
		if account:
			return ['{}/xmltv.php?username={}&password={}'.format(account['server'], quote_plus(account['username']), quote_plus(account['password']))]
		return []

	def _create_epgimport_source(self, feeds, group=None):
		"""Create epg-importer source file, feeds is a list with the alternative addresses of each feed
		"""
		indent = "  "
		provider_safe_filename = self._get_safe_provider_filename()
		source_name = '{} - {}'.format(provider_safe_filename, group) if group else provider_safe_filename

		channels_filename = os.path.join(EPGIMPORTPATH, 'suls_iptv_{}_channels.xml'.format(provider_safe_filename))

		# write providers epg feed
		source_filename = os.path.join(EPGIMPORTPATH, 'suls_iptv_{}.sources.xml'
									.format(get_safe_filename(source_name)))

		if not feeds:
			if os.path.isfile(source_filename):
				os.remove(source_filename)
			return

		offset = ' offset="{:+03d}00"'.format(self.config.epg_offset) if self.config.epg_offset else ''
		with open(source_filename, 'w', encoding='utf-8') as f:
			f.write('<sources>\n')
			f.write('{}<sourcecat sourcecatname="IPTV Bouquet Maker - E2m3u2bouquet">\n'.format(indent))
			for num, urls in enumerate(feeds, 1):
				description = source_name if num == 1 else '{} {}'.format(source_name, num)
				f.write('{}<source type="gen_xmltv" nocheck="1"{} channels="{}">\n'
						.format(2 * indent, offset, channels_filename))
				f.write('{}<description>{}</description>\n'.format(3 * indent, xml_escape(description)))
				for url in urls:
					f.write('{}<url><![CDATA[{}]]></url>\n'.format(3 * indent, url))
				f.write('{}</source>\n'.format(2 * indent))
			f.write('{}</sourcecat>\n'.format(indent))
			f.write('</sources>\n')

	def _get_service_ids(self, channel, used_keys):
		"""Service, transport stream and network id of a channel. They depend on the names only, so EPG, picons
		and timers still match if the provider adds, removes or moves channels
		"""
		key = '\n'.join((self.config.name, channel['group-title'], channel['stream-name']))
		used_keys[key] = used_keys.get(key, 0) + 1
		if used_keys[key] > 1:  # the same name again
			key = '{}\n{}'.format(key, used_keys[key])
		digest = hashlib.md5(key.encode('utf-8')).hexdigest()
		return ':'.join('{:X}'.format(int(digest[i:i + 4], 16) or 1) for i in (0, 4, 8))

	def _extract_user_details_from_url(self):
		"""Extract username & password from m3u_url """
		if self.config.m3u_url:
			parsed = urlparse(self.config.m3u_url)
			username_param = parse_qs(parsed.query).get('username')
			if username_param:
				self.config.username = username_param[0]
			password_param = parse_qs(parsed.query).get('password')
			if password_param:
				self.config.password = password_param[0]

	def _update_status(self, message):
		text = '{}: {}'.format(self.config.name, message)
		if Status.is_running:  # the bouquet selection reads the playlist, too
			Status.message = text
		print('[e2m3u2b] {}'.format(text), file=log)

	def _add_warning(self, message):
		"""Add a message that is shown at the end of the update"""
		message = '{}: {}'.format(self.config.name, message)
		print('[e2m3u2b] {}'.format(message), file=log)
		Status.warnings.append(message)

	def _download(self, url, **options):
		"""Return a small text file, empty if this is not possible"""
		try:
			r = requests.get(url, headers=myheaders, timeout=DOWNLOAD_TIMEOUT, **options)
			r.raise_for_status()
			return r.content.decode('utf-8', 'ignore')
		except requests.RequestException as e:  # the message of the exception contains the login
			print('[e2m3u2b] download error: ', type(e).__name__, file=log)
			return ''

	def _get_safe_provider_filename(self):
		return self.config.get_file_name()

	def prepare_config(self):
		"""Fill in the defaults and the username and password of the urls"""
		self.config = config = copy(self.config)  # the login must not get into the urls of the config file
		if not config.icon_path:
			config.icon_path = PICONSPATH
		if config.name is None:
			config.name = 'E2m3u2Bouquet'
		if config.username is None or config.password is None:
			self._extract_user_details_from_url()
		config.username = config.username or ''
		config.password = config.password or ''

		username, password = quote_plus(config.username), quote_plus(config.password)
		for name in ('m3u_url', 'epg_url', 'bouquet_url'):
			setattr(config, name, (getattr(config, name) or '').replace('USERNAME', username).replace('PASSWORD', password))
		if config.bouquet_download and not config.bouquet_url:
			address, found, _rest = config.m3u_url.partition('get.php')
			if found:
				config.bouquet_url = '{}{}?username={}&password={}&type=dreambox&output=ts'.format(address, found, username, password)

	def load_channels(self):
		"""Read the channels from the Xtream API or the m3u file"""
		if self.config.xtream_api and self.load_xtream_channels():
			return
		if self.config.bouquet_url:
			self.download_panel_bouquet()
		self.download_m3u()
		if self._m3u_file:
			self.parse_m3u()

	def _get_state_file(self):
		return os.path.join(CFGPATH, self._get_safe_provider_filename() + '-state.json')

	def _is_playlist_plausible(self):
		"""False if most of the channels are suddenly missing, the bouquets are kept then. A playlist that stays
		short is used after some days
		"""
		now = int(time.time())
		count = sum(1 for channels in self._dictchannels.values() for x in channels if x.get('category_type') != 'vod')
		parsed = urlparse(self.config.m3u_url or '')
		source = '{}{}'.format(parsed.netloc.rpartition('@')[2], parsed.path)
		state = read_json(self._get_state_file(), {})
		last = to_int(state.get('channels'))
		short_since = to_int(state.get('short_since'))
		if (not self.accept_short_playlist and state.get('source') == source and last >= SHORT_PLAYLIST_MIN
				and count < last * SHORT_PLAYLIST_RATIO and (not short_since or now - short_since < SHORT_PLAYLIST_DAYS * 86400)):
			state['short_since'] = short_since or now
			plausible = False
			self._add_warning(_('only {} instead of {} channels, the bouquets are not changed').format(count, last))
		else:
			state.update(source=source, channels=count, short_since=0)
			plausible = True
		write_file(self._get_state_file(), json.dumps(state))
		return plausible

	def process_provider(self):
		self.prepare_config()
		self.load_channels()
		if not self._dictchannels:
			self._add_warning(_('no channels, the bouquets are not changed'))
			return
		if not self._is_playlist_plausible():
			return
		self.filter_channels()

		if self._dictchannels:
			os.makedirs(CFGPATH, exist_ok=True)
			self.parse_data()
			self.parse_map_xmltvsources_xml()
			# with the names and ids of the playlist, before they are changed below
			self.save_map_xml()
			self.clean_channel_names()
			self.match_epg()
			if self.config.picons:
				self.download_picons()
			self.create_bouquets()
			self.create_epgimporter_config()

	def provider_update(self):
		"""Some providers have a file with their current name and addresses, return True if it was read"""
		if not (self.config.provider_update_url and self.config.username and self.config.password):
			return False
		if time.time() - to_int(self.config.last_provider_update) < PROVIDER_UPDATE_HOURS * 3600:
			return False
		self._update_status(_('Reading the new data of the provider...'))
		# providers may use their own certificates
		fields = [x.strip() for x in self._download(self.config.provider_update_url, verify=False).partition('\n')[0].split(',')]
		if len(fields) < 3 or not fields[0] or not fields[1]:
			return False
		old_name = self._get_safe_provider_filename()
		self.config.name, self.config.m3u_url, self.config.epg_url = fields[:3]
		rename_provider_files(old_name, self._get_safe_provider_filename())
		self.config.last_provider_update = int(time.time())
		return True

	def _get_xtream_account(self):
		"""Server and login if the address of the playlist is one of an Xtream Codes server"""
		parsed = urlparse(self.config.m3u_url or '')
		params = parse_qs(parsed.query)
		if parsed.scheme in ('http', 'https') and parsed.path.endswith('/get.php') and params.get('username') and params.get('password'):
			return {'server': '{}://{}{}'.format(parsed.scheme, parsed.netloc, parsed.path[:-len('/get.php')]),
					'username': params['username'][0],
					'password': params['password'][0],
					'extension': 'm3u8' if params.get('output', ['ts'])[0] in ('m3u8', 'hls') else 'ts'}
		return None

	@staticmethod
	def xtream_request(account, action=None, **options):
		params = dict(options, username=account['username'], password=account['password'])
		if action:
			params['action'] = action
		with requests.get(account['server'] + '/player_api.php', params=params, headers=myheaders, timeout=DOWNLOAD_TIMEOUT) as r:
			r.raise_for_status()
			return r.json()

	def _xtream_list(self, account, action):
		data = self.xtream_request(account, action)
		if isinstance(data, dict):  # some servers number the entries
			data = data.values()
		return [x for x in data or [] if isinstance(x, dict)]

	def get_account_info(self):
		"""Return the account data of an Xtream Codes server, None if there are none"""
		self.prepare_config()
		account = self._get_xtream_account()
		if account:
			try:
				info = self.xtream_request(account)
				if isinstance(info, dict) and isinstance(info.get('user_info'), dict):
					return info['user_info']
			except Exception as e:  # the message of the exception contains the login
				print('[e2m3u2b] Xtream API error: ', type(e).__name__, file=log)
		return None

	def get_expiry_warning(self, days):
		"""Return the time the account ends if this is within the days and was not reported today, else None"""
		if not self._get_xtream_account():
			return None
		expires = to_int((self.get_account_info() or {}).get('exp_date'))
		if not expires or expires - time.time() > days * 86400:
			return None
		state = read_json(self._get_state_file(), {})
		today = time.strftime('%Y-%m-%d', time.localtime(time.time()))
		if state.get('expiry_reported') == today:
			return None
		state['expiry_reported'] = today
		write_file(self._get_state_file(), json.dumps(state))
		return expires

	def load_xtream_channels(self):
		"""Read live channels and movies from the Xtream API, False if this is not possible"""
		account = self._get_xtream_account()
		if not account:
			return False
		self._update_status(_('Reading the channels from the Xtream API...'))
		login = '{}/{}'.format(quote(account['username'], safe=''), quote(account['password'], safe=''))
		channels = OrderedDict()
		panel_bouquet = {}
		try:
			for action, path, is_vod in (('live', 'live', False), ('vod', 'movie', True)):
				titles = {}
				for category in self._xtream_list(account, 'get_{}_categories'.format(action)):
					title = str(category.get('category_name') or 'None').strip()
					titles[str(category.get('category_id'))] = 'VOD - {}'.format(title) if is_vod else title
					channels.setdefault(titles[str(category.get('category_id'))], [])
				for stream in self._xtream_list(account, 'get_{}_streams'.format(action)):
					stream_id = to_int(stream.get('stream_id'))
					name = str(stream.get('name') or '').strip()
					if not stream_id or not name:
						continue
					service_dict = self._new_service()
					service_dict['stream-name'] = name
					service_dict['tvg-id'] = str(stream.get('epg_channel_id') or '')
					service_dict['tvg-logo'] = str(stream.get('stream_icon') or '')
					service_dict['group-title'] = titles.get(str(stream.get('category_id')), 'VOD - None' if is_vod else 'None')
					stream_file = '{}.{}'.format(stream_id, (stream.get('container_extension') or 'mp4') if is_vod else account['extension'])
					service_dict['stream-url'] = '{}/{}/{}/{}'.format(account['server'], path, login, stream_file)
					self._set_stream_type(service_dict, is_vod)
					channels.setdefault(service_dict['group-title'], []).append(service_dict)
					if self.config.bouquet_download and not is_vod:
						custom_sid = str(stream.get('custom_sid') or '').strip(':').split(':')[-9:]
						if len(custom_sid) == 9 and any(x.strip('0') for x in custom_sid[2:]):
							panel_bouquet[stream_file] = ':'.join(custom_sid)
		except Exception as e:  # the message of the exception contains the login
			print('[e2m3u2b] Xtream API error, the m3u file is used: ', type(e).__name__, file=log)
			return False
		channels = OrderedDict((title, streams) for title, streams in channels.items() if streams)
		if not channels:
			print('[e2m3u2b] no channels from the Xtream API, the m3u file is used', file=log)
			return False
		self._dictchannels = channels
		self._panel_bouquet = panel_bouquet
		return True

	def download_m3u(self):
		"""Download the playlist or use the one on the receiver"""
		self._m3u_file = None
		self._m3u_is_temp = False
		local_path = get_local_path(self.config.m3u_url)
		if local_path:
			if os.path.isfile(local_path):
				self._m3u_file = local_path
			else:
				self._update_status(_('The file {} does not exist').format(local_path))
			return

		self._update_status(_('Downloading the playlist...'))
		handle, filename = tempfile.mkstemp(prefix='e2m3u2bouquet', suffix='.m3u')
		downloaded = False
		with os.fdopen(handle, 'wb') as f:
			try:
				with requests.get(self.config.m3u_url, headers=myheaders, timeout=DOWNLOAD_TIMEOUT, stream=True) as r:
					if r.status_code == 200:
						for chunk in r.iter_content(65536):
							f.write(chunk)
						length = to_int(r.headers.get('Content-Length'))
						downloaded = r.raw.tell() >= length
						if not downloaded:
							print('[e2m3u2b] m3u download incomplete: {} of {} bytes'.format(r.raw.tell(), length), file=log)
					else:
						print('[e2m3u2b] m3u download, status code: ', r.status_code, file=log)
			except Exception as e:  # the message of the exception contains the login
				print('[e2m3u2b] m3u download error: ', type(e).__name__, file=log)
		if downloaded:
			self._m3u_file = filename
			self._m3u_is_temp = True
		else:
			os.remove(filename)
			self._update_status(_('Unable to download the playlist'))

	def _parse_m3u_header(self, line):
		"""Addresses of the EPG in the first line of the playlist"""
		for urls in re.findall(r'(?:url-tvg|x-tvg-url|tvg-url|url-epg)\s*=\s*"([^"]*)"', line, re.IGNORECASE):
			for url in re.split(r'\s*,\s*(?=https?://)', xml_unescape(urls.strip())):
				if url.startswith(('http://', 'https://')) and url not in self._playlist_epg_urls:
					self._playlist_epg_urls.append(url)

	@staticmethod
	def _get_http_headers(service_dict, options):
		"""HTTP headers for the player, from #EXTVLCOPT lines or attributes of the #EXTINF line"""
		headers = []
		for header, names in (('User-Agent', ('http-user-agent', 'user-agent')), ('Referer', ('http-referrer', 'http-referer'))):
			value = next((source[name] for source in (options, service_dict) for name in names if source.get(name)), None)
			if value:
				headers.append('{}={}'.format(header, value.replace('&', '%26')))
		return '&'.join(headers)

	def parse_m3u(self):
		"""Read the channels of the playlist"""
		self._update_status(_('Reading the playlist...'))
		service = {}
		attributes = {}
		has_info = False  # a group or other attributes, lines without them are not used
		in_service = False  # between the #EXTINF line and the url
		vlc_options = {}
		try:
			with open_playlist(self._m3u_file) as f:
				for line in f:
					line = line.strip()
					if line.startswith('#EXTINF:'):
						in_service = True
						service = self._new_service()
						has_info = 'tvg-' in line or 'group-' in line
						attributes = self._parse_extinf(line, service, has_info)
					elif line.startswith('#EXTGRP:'):  # group of the current service, group-title has priority
						group = xml_unescape(line[8:].strip())
						if in_service and group and service['group-title'] in ('', 'None'):
							service['group-title'] = group
							has_info = True
					elif line.startswith('#EXTVLCOPT:'):
						name, _sep, value = line[11:].partition('=')
						vlc_options[name.strip().lower()] = value.strip()
					elif line.startswith('#'):
						if line.startswith('#EXTM3U'):
							self._parse_m3u_header(line)
					elif in_service and has_info and STREAM_URL.search(line):
						in_service = False
						service['stream-url'] = line
						headers = self._get_http_headers(attributes, vlc_options)
						if headers:
							service['http-headers'] = headers
						vlc_options = {}
						self._set_streamtypes_vodcats(service)
						service['group-title'] = sys.intern(service['group-title'])  # one text for all channels of a group
						self._dictchannels.setdefault(service['group-title'], []).append(service)
			if not self._dictchannels:
				print('[e2m3u2b] no channels with a group or tvg attributes, the address of the playlist needs type=m3u_plus', file=log)
		finally:
			if self._m3u_is_temp:
				os.remove(self._m3u_file)

	@staticmethod
	def _parse_extinf(line, service, has_info):
		"""Fill in name, id, logo and group of the channel, return all attributes"""
		name = line.rpartition('",')[2] if '",' in line else line.rpartition('"')[2].partition(',')[2]
		service['stream-name'] = xml_unescape(name.strip())
		if not has_info:
			return {}
		parts = line.partition(' ')[2].split('"')
		attributes = dict((parts[i].lower().strip(' ='), xml_unescape(parts[i + 1])) for i in range(0, len(parts) - 2, 2))
		service['tvg-id'] = attributes.get('tvg-id', '')
		service['tvg-logo'] = attributes.get('tvg-logo', '')
		service['group-title'] = attributes.get('group-title') or 'None'
		return attributes

	@staticmethod
	def _get_quality(name):
		"""Return the name without the quality and the quality: 1 SD, 2 HD, 3 UHD"""
		return ''.join(x for x in epgmatch.QUALITY_ANY.sub(' ', name).lower() if x.isalnum() or x in '+&'), epgmatch.get_quality(name)

	def _get_live_channels(self):
		"""Return the channels of all live bouquets as lists"""
		return [[x for x in self._dictchannels[cat] if not is_placeholder(x)]
				for cat in self._category_order if cat in self._dictchannels and self._is_live(cat)]

	def clean_channel_names(self):
		"""Shorten the names that are displayed. Everything else, e.g. the override file, uses the names of the playlist"""
		rules = []
		for rule in self.config.name_rules.split(';;'):
			pattern, _sep, replacement = rule.partition('=>')
			if pattern.strip():
				try:
					rules.append((re.compile(pattern.strip(), re.IGNORECASE), replacement.strip()))
				except re.error as e:
					print('[e2m3u2b] invalid rule for the names: ', e, file=log)
		if not rules and not self.config.clean_names:
			return
		for channels in self._get_live_channels():
			titles = []
			for x in channels:
				title = x['stream-name']
				if self.config.clean_names in ('country', 'all'):
					title = epgmatch.split_country(title, x['group-title'])[1]
				for pattern, replacement in rules:
					try:
						title = pattern.sub(replacement, title)
					except (re.error, IndexError):  # a group that does not exist
						pass
				titles.append(' '.join(title.split()) or x['stream-name'])
			if self.config.clean_names in ('quality', 'all'):
				short_titles = [epgmatch.remove_quality(title) for title in titles]
				count = {}
				for title in short_titles:
					count[title.lower()] = count.get(title.lower(), 0) + 1
				# "RTL HD" and "RTL SD" must not get the same name
				titles = [short if short and count[short.lower()] == 1 else title for title, short in zip(titles, short_titles)]
			for x, title in zip(channels, titles):
				x['title'] = title

	def _read_epg_channels(self, url):
		"""Read the list with the channels at the start of an XMLTV file"""
		path = get_local_path(url)
		if path:
			with open(path, 'rb') as f:
				return epgmatch.read_xmltv_channels(iter(lambda: f.read(65536), b''))
		with requests.get(url, headers=myheaders, timeout=DOWNLOAD_TIMEOUT, stream=True) as r:
			r.raise_for_status()
			return epgmatch.read_xmltv_channels(r.iter_content(65536))

	def _get_epg_channels(self):
		"""Return the ids and names of the channels of all EPG sources"""
		self._update_status(_('Reading the channels of the EPG...'))
		cache_file = os.path.join(CFGPATH, self._get_safe_provider_filename() + '-epg-channels.json')
		feeds = [[url] for url in self._get_epg_feeds()] + list(self._xmltv_sources_list.values())
		# the addresses contain the login
		source = hashlib.sha256(repr(feeds).encode('utf-8')).hexdigest()
		cache = read_json(cache_file, {})
		if cache.get('source') == source and 0 <= time.time() - to_int(cache.get('time')) < EPG_CHANNELS_HOURS * 3600:
			return cache['channels']
		channels = {}
		complete = True
		for urls in feeds:
			for url in urls:
				try:
					found = self._read_epg_channels(url)
				except Exception as e:  # the message of the exception contains the login
					print('[e2m3u2b] unable to read the channels of the EPG: ', type(e).__name__, file=log)
					continue
				if found:
					for channel_id, names in found.items():
						channels.setdefault(channel_id, names)
					break
			else:
				complete = False
		if not complete and cache.get('source') == source:  # better old names than none
			channels = dict(cache['channels'], **channels)
		if channels:
			write_file(cache_file, json.dumps({'source': source, 'time': int(time.time()) if complete else 0, 'channels': channels}, ensure_ascii=False))
		return channels

	def match_epg(self):
		"""Use the EPG and picon of satellite channels and find missing ids of the EPG by name"""
		assigned = read_json(os.path.join(CFGPATH, self._get_safe_provider_filename() + '-epg-map.json'), {})
		if not (assigned or self.config.dvb_epg or self.config.epg_match):
			return
		countries = epgmatch.get_countries(self.config.epg_countries)
		dvb_channels = epgmatch.get_dvb_index(epgmatch.read_dvb_channels(ENIGMAPATH)) if self.config.dvb_epg else {}
		epg_channels = epgmatch.XmltvIndex(self._get_epg_channels(), countries) if self.config.epg_match else None
		count = {'dvb': 0, 'epg': 0}
		for x in (x for channels in self._get_live_channels() for x in channels):
			if x.get('serviceRefOverride'):
				continue
			name, group = x['stream-name'], x['group-title']
			choice = assigned.get(name)
			dvb_ref = None
			if choice is not None:  # assigned by the user
				dvb_ref = choice.get('ref')
				x['tvg-id'] = choice.get('id') or x['tvg-id']
			elif dvb_channels and not x.get('panel-ref'):
				dvb_ref = (epgmatch.find_dvb_channel(name, group, dvb_channels, countries) or (None, None))[1]
			if dvb_ref:
				x['serviceRef'] = '{}:{}'.format(x['stream-type'], dvb_ref.partition(':')[2])
				x['dvb-epg'] = True
				count['dvb'] += 1
			elif choice is None and epg_channels and epg_channels.ids and not x.get('tvg-id-override') and x['tvg-id'].lower() not in epg_channels.ids:
				epg_id = epg_channels.find(name, group)
				if epg_id:
					x['tvg-id'] = epg_id
					count['epg'] += 1
		print('[e2m3u2b] EPG of satellite channels: {dvb}, EPG found by name: {epg}'.format(**count), file=log)

	def load_groups(self):
		"""Return the bouquets of the playlist in the order of the override file"""
		self.prepare_config()
		account = self._get_xtream_account() if self.config.xtream_api else None
		if account:
			try:
				for action, is_vod in (('live', False), ('vod', True)):
					for category in self._xtream_list(account, 'get_{}_categories'.format(action)):
						title = str(category.get('category_name') or 'None').strip()
						title = 'VOD - {}'.format(title) if is_vod else title
						self._dictchannels[title] = [{'category_type': 'vod' if is_vod else 'live'}]
			except Exception as e:  # the message of the exception contains the login
				print('[e2m3u2b] Xtream API error, the m3u file is used: ', type(e).__name__, file=log)
				self._dictchannels.clear()
		if not self._dictchannels:
			self.download_m3u()
			if self._m3u_file:
				self.parse_m3u()
		if not self._dictchannels:
			return []

		self._sort_categories()
		self._move_vod_categories()
		vod_enabled = self._category_options.get('VOD', {}).get('enabled', True)
		groups = []
		for cat in self._category_order:
			if cat in self._dictchannels:
				options = self._category_options[cat]
				is_vod = options.get('type', 'live') == 'vod'
				groups.append({'name': cat, 'title': get_category_title(cat, self._category_options), 'vod': is_vod,
							'enabled': options.get('enabled', True) and (vod_enabled or not is_vod)})
		return groups

	def save_groups(self, groups):
		"""Write order and state of the bouquets to the override file, everything else in it is kept"""
		mapping_file = self._get_mapping_file()
		if mapping_file:
			root = ET.parse(mapping_file, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()
		else:
			os.makedirs(CFGPATH, exist_ok=True)
			mapping_file = os.path.join(CFGPATH, self._get_safe_provider_filename() + '-sort-override.xml')
			root = ET.Element('mapping')
		categories = root.find('categories')
		if categories is None:
			categories = ET.Element('categories')
			root.insert(0, categories)
		nodes = OrderedDict((node.get('name'), node) for node in categories.findall('category'))
		for node in nodes.values():
			categories.remove(node)

		def add(name, enabled):
			node = nodes.pop(name, None)
			if node is None:
				node = ET.Element('category', {'name': name, 'nameOverride': ''})
			node.set('enabled', 'true' if enabled else 'false')
			node.tail = '\n    '
			categories.append(node)

		vod_output = False
		for group in groups:
			if group['vod'] and not vod_output:
				# the position of all VOD bouquets
				add('VOD', any(x['enabled'] for x in groups if x['vod']))
				vod_output = True
			add(group['name'], group['enabled'])
		for node in nodes.values():  # bouquets that are not in the playlist at the moment
			categories.append(node)

		with open(mapping_file + '.new', 'wb') as f:
			f.write(ET.tostring(root, encoding='utf-8', xml_declaration=True))
		os.replace(mapping_file + '.new', mapping_file)

	def filter_channels(self):
		"""Remove the live channels the user does not want"""
		exclude = None
		if self.config.exclude_regex:
			try:
				exclude = re.compile(self.config.exclude_regex, re.IGNORECASE)
			except re.error as e:
				print('[e2m3u2b] invalid channel filter: ', e, file=log)
		if not (exclude or self.config.quality_filter or self.config.remove_duplicates):
			return

		removed = 0
		for cat in list(self._dictchannels):
			channels = self._dictchannels[cat]
			if not channels or channels[0].get('category_type') == 'vod':
				continue
			kept = channels
			if exclude:
				kept = [x for x in kept if not exclude.search(x['stream-name'])]
			if self.config.quality_filter == 'no_uhd':
				kept = [x for x in kept if self._get_quality(x['stream-name'])[1] < 3]
			elif self.config.quality_filter == 'no_sd':
				qualities = [self._get_quality(x['stream-name']) for x in kept]
				better = set(name for name, quality in qualities if quality > 1)
				kept = [x for x, (name, quality) in zip(kept, qualities) if quality > 1 or name not in better]
			if self.config.remove_duplicates:
				first = {}
				for x in kept:
					first.setdefault(x['stream-name'].lower(), x)
				kept = list(first.values())
			removed += len(channels) - len(kept)
			if kept:
				self._dictchannels[cat] = kept
			else:
				del self._dictchannels[cat]
		print('[e2m3u2b] channels removed by the filters: ', removed, file=log)

	def _sort_categories(self):
		"""Sort the bouquets as in the override file, new ones are at the end"""
		self._category_order = list(OrderedDict.fromkeys(self._parse_map_bouquet_xml() + list(self._dictchannels)))
		self._set_category_type()

	def _move_vod_categories(self):
		"""Move all bouquets with movies to the position of the entry VOD of the override file or to the end"""
		vod_categories = [cat for cat in self._category_order if not self._is_live(cat)]
		if vod_categories:
			index = self._category_order.index('VOD') if 'VOD' in self._category_order else len(self._category_order)
			before, after = ([x for x in part if self._is_live(x) and (x != 'VOD' or x in self._dictchannels)] for part in (self._category_order[:index], self._category_order[index:]))
			self._category_order = before + vod_categories + after

	def parse_data(self):
		"""Apply the override file and set the service references"""
		self._sort_categories()
		self._parse_map_channels_xml()
		used_keys = {}
		for cat in self._category_order:
			for x in self._dictchannels.get(cat, []):
				if is_placeholder(x):
					continue
				service_ids = self._get_service_ids(x, used_keys)
				if x.get('serviceRefOverride'):
					continue
				panel_ref = self._panel_bouquet.get(x['stream-url'].rpartition('/')[2])
				if panel_ref:
					x['serviceRef'] = '{}:{}'.format(x['stream-type'], panel_ref)
					x['panel-ref'] = True
				else:
					x['serviceRef'] = '{}:0:1:{}:0:0:0:0'.format(x['stream-type'], service_ids)
		self._move_vod_categories()

	def download_panel_bouquet(self):
		"""Read the service references of the bouquet of the provider, the key is the file name of the stream"""
		self._update_status(_('Downloading the bouquet of the provider...'))
		for line in self._download(self.config.bouquet_url).splitlines():
			fields = line.strip().split(':')
			if line.startswith('#SERVICE') and len(fields) == 11:
				key = fields[10].rpartition('/')[2]
				value = ':'.join(fields[1:10])
				if '/' in fields[10] and key and value != '0:1:0:0:0:0:0:0:0':
					self._panel_bouquet[key] = value

	def download_picons(self):
		try:
			os.makedirs(self.config.icon_path, exist_ok=True)
		except OSError as e:  # the bouquets are more important
			print('[e2m3u2b] unable to create the picon directory: ', e, file=log)
			return
		jobs = queue.Queue()
		names = set()
		for cat, channels in self._dictchannels.items():
			# no Picons for VOD and disabled bouquets
			if self._is_live(cat) and self._is_enabled(cat):
				for x in channels:
					if not is_placeholder(x) and x['enabled'] and x['tvg-logo']:
						name = self._get_picon_name(x)
						if name not in names:  # two threads must not write the same file
							names.add(name)
							jobs.put(x)
		self._update_status(_('Downloading the picons...'))

		def worker():
			while True:
				try:
					channel = jobs.get_nowait()
				except queue.Empty:
					return
				try:
					self._download_picon_file(channel)
				except Exception as e:
					print('[e2m3u2b] picon error: ', type(e).__name__, file=log)
				Status.message = '{}: {} {}/{}'.format(self.config.name, _('Downloading the picons...'), len(names) - jobs.qsize(), len(names))

		threads = [threading.Thread(target=worker) for _i in range(min(PICON_THREADS, len(names)))]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join()

	def parse_map_xmltvsources_xml(self):
		"""Read the additional EPG sources of the override file"""
		self._xmltv_sources_list = {}
		for group in self._get_mapping().findall('.//xmltvextrasources/group'):
			if group.get('id'):
				self._xmltv_sources_list[group.get('id')] = [url.text.strip() for url in group if url.text and url.text.strip()]

	def save_map_xml(self):
		"""Write the file that can be used as override file"""
		def write(level, tag, end='>', **attributes):
			f.write('{}<{}{}{}\r\n'.format('  ' * level, tag, ''.join(' {}="{}"'.format(key, xml_escape(value)) for key, value in attributes.items()), end))

		def write_category(name, title, enabled, **options):
			write(2, 'category', ' />', name=name, nameOverride=title, enabled=str(enabled).lower(), **options)

		provider_filename = self._get_safe_provider_filename()
		with open(os.path.join(CFGPATH, provider_filename + '-sort-current.xml'), 'w', encoding='utf-8', newline='') as f:
			f.write(MAPPING_HELP.format(provider_filename).replace('\n', '\r\n'))
			f.write('<mapping>\r\n')

			write(1, 'xmltvextrasources')
			if not self._xmltv_sources_list:
				f.write(MAPPING_SOURCES_EXAMPLE.replace('\n', '\r\n'))
			for group, urls in self._xmltv_sources_list.items():
				write(2, 'group', id=group)
				for url in urls:
					f.write('      <url>{}</url>\r\n'.format(xml_escape(url)))
				write(2, '/group')
			write(1, '/xmltvextrasources')

			write(1, 'categories')
			vod_written = False
			for cat in self._category_order:
				if cat not in self._dictchannels:
					continue
				options = self._category_options.get(cat, {})
				if self._is_live(cat):
					write_category(cat, options.get('nameOverride', ''), options.get('enabled', True), customCategory=str(options.get('customCategory', False)).lower())
					continue
				if not vod_written:
					# the position of all VOD bouquets
					vod_options = self._category_options.get('VOD', {})
					write_category('VOD', vod_options.get('nameOverride', ''), vod_options.get('enabled', True))
					vod_written = True
				if options.get('override'):
					# only the VOD categories of the override file, there can be hundreds
					write_category(cat, '', options.get('enabled', True))
			write(1, '/categories')

			write(1, 'channels')
			for cat in self._category_order:
				if cat not in self._dictchannels or not self._is_live(cat):
					continue
				f.write('    {}\r\n'.format(xml_comment(cat)))
				for x in self._dictchannels[cat]:
					if is_placeholder(x):
						write(2, 'channel', ' />', name='placeholder', category=cat)
					else:
						write(2, 'channel', ' />', **{'name': x['stream-name'], 'nameOverride': x['nameOverride'], 'tvg-id': x['tvg-id'], 'enabled': str(x['enabled']).lower(),
							'category': x['group-title'], 'categoryOverride': x['categoryOverride'], 'serviceRef': x['serviceRef'], 'clearStreamUrl': 'false' if x['stream-url'] else 'true'})
			write(1, '/channels')
			f.write('</mapping>')

	def _create_folder_bouquet(self, iptv_bouquets):
		"""Create a bouquet that contains the other bouquets of the provider"""
		with self._open_bouquet('', self.config.name) as f:
			f.writelines(iptv_bouquets)
		return [self._get_bouquet_index_name('')]

	def _create_new_channels_bouquet(self):
		"""Create a bouquet with the live channels the provider has added in the last days"""
		known_file = os.path.join(CFGPATH, '{}-known-channels.json'.format(self._get_safe_provider_filename()))
		known = read_json(known_file)

		now = int(time.time())
		channels = {}  # name: first and last time the channel was in the playlist
		new = []
		for cat in self._category_order:
			if not self._is_live(cat):
				continue
			for x in self._dictchannels.get(cat, []):
				if is_placeholder(x):
					continue
				key = '{}\n{}'.format(x['group-title'], x['stream-name'])
				# nothing is new if the bouquet is created for the first time
				first = known.get(key, [now])[0] if known is not None else 0
				channels[key] = [first, now]
				if first > now - NEW_CHANNEL_DAYS * 86400 and x['enabled'] and self._is_enabled(cat):
					new.append(x)
		for key, times in (known or {}).items():
			if key not in channels and times[1] > now - KNOWN_CHANNEL_DAYS * 86400:
				channels[key] = times
		write_file(known_file, json.dumps(channels, ensure_ascii=False))

		if not new:
			return []
		with self._open_bouquet('-new-', '{} - {}'.format(self.config.name, _('New channels'))) as f:
			for x in new:
				self._save_bouquet_entry(f, x)
		return [self._get_bouquet_index_name('-new-')]

	def create_bouquets(self):
		"""Create the Enigma2 bouquets"""
		self._update_status(_('Creating the bouquets...'))
		self._bouquet_files = set()
		index = []
		if self.config.all_bouquet:
			index.append(self._get_bouquet_index_name(self._create_all_bouquet()))

		vod_title = self._category_options.get('VOD', {}).get('nameOverride')
		needs_offset = not self.config.all_bouquet  # 100 empty entries at the start of the first bouquet for the numbers
		vod_written = False
		cat_filenames = set()
		for cat_num, cat in enumerate(self._category_order):
			if cat not in self._dictchannels or not self._is_enabled(cat):
				continue
			cat_title = get_category_title(cat, self._category_options)
			# keep "Sport" and "Sport+" apart, provider names stay as they are (override file names depend on them)
			cat_filename = get_safe_filename(cat_title.replace('&', 'and').replace('+', '_plus'), 'cat{}'.format(cat_num))
			if cat_filename in cat_filenames:  # names that only differ in letters a file name can't have
				cat_filename = '{}_{}'.format(cat_filename, cat_num)
			cat_filenames.add(cat_filename)

			categories = None
			if self._is_live(cat):
				bouquet_title = self._category_options[cat].get('nameOverride') or '{} - {}'.format(self.config.name, cat_title)
			elif self.config.multi_vod:
				bouquet_title = '{} - {}'.format(vod_title, cat_title.replace('VOD - ', '')) if vod_title else '{} - {}'.format(self.config.name, cat_title)
			elif vod_written:
				continue
			else:  # all movies in one bouquet
				vod_written = True
				cat_filename = 'VOD'
				bouquet_title = vod_title or '{} - VOD'.format(self.config.name)
				categories = [x for x in self._category_order if x in self._dictchannels and not self._is_live(x) and self._is_enabled(x)]

			with self._open_bouquet(cat_filename, bouquet_title) as f:
				count = 0
				if needs_offset:
					f.write('{}\n'.format(PLACEHOLDER_SERVICE) * 100)
					count = 1
					needs_offset = False
				for x in categories or [cat]:
					if categories:
						f.write(MARKER.format(x))
					count = self._write_channels(f, self._dictchannels[x], count)
			index.append(self._get_bouquet_index_name(cat_filename))

		if self.config.new_bouquet:
			index.extend(self._create_new_channels_bouquet())
		if self.config.bouquet_folder and index:
			index = self._create_folder_bouquet(index)
		self._save_bouquet_index_entries(index)
		if index:
			self._remove_old_bouquets()

	def create_epgimporter_config(self):
		"""Create the files for the EPG-Importer"""
		self._update_status(_('Creating the EPG sources...'))
		os.makedirs(EPGIMPORTPATH, exist_ok=True)
		with open(os.path.join(EPGIMPORTPATH, 'suls_iptv_{}_channels.xml'.format(self._get_safe_provider_filename())), 'w', encoding='utf-8') as f:
			f.write('<channels>\n')
			for cat in self._category_order:
				if cat not in self._dictchannels or not self._is_live(cat) or not self._is_enabled(cat):
					continue
				f.write('  {}\n'.format(xml_comment(get_category_title(cat, self._category_options))))
				for x in self._dictchannels[cat]:
					# satellite channels have their own EPG
					if not is_placeholder(x) and x['enabled'] and not x.get('dvb-epg'):
						# the EPG always belongs to stream type 1
						f.write('  <channel id="{}">1:{}:http%3a//example.m3u8</channel> {}\n'.format(
							xml_escape(x['tvg-id'] or x['nameOverride'] or x['stream-name']), x['serviceRef'].partition(':')[2], xml_comment(get_service_title(x))))
			f.write('</channels>\n')

		self._create_epgimport_source([[url] for url in self._get_epg_feeds()])
		for group, urls in self._xmltv_sources_list.items():
			self._create_epgimport_source([urls], group)


def _get_keyword_pattern(keyword):
	"""Regular expression of a keyword, * is any part of a word"""
	return re.compile(r'(?<!\w){}(?!\w)'.format(re.escape(' '.join(keyword.split())).replace(r'\*', r'\w*')), re.IGNORECASE)


def create_favourites_bouquet(keywords, name):
	"""Create a bouquet with the live channels of all providers that match the keywords, in the order of the keywords.
	"=ZDF" is only the channel with this name in any quality
	"""
	path = os.path.join(ENIGMAPATH, FAVOURITES_BOUQUET)
	index = read_bouquet_index()
	entries = []
	keywords = [x.strip() for x in keywords.split(',') if x.strip(' =*')]
	if keywords:
		channels = OrderedDict()
		names = get_provider_names()
		for provider_name in names:
			# files of the live bouquets, also inside of a bouquet with all bouquets of a provider
			start = 'bouquet.suls_iptv_{}_'.format(provider_name)
			files = []
			for line in index:
				if is_provider_bouquet(line, provider_name, names):
					fname = line.split('"')[1]
					if fname == 'user{}.tv'.format(start):
						with open(os.path.join(ENIGMAPATH, fname), encoding='utf-8') as f:
							files.extend(x.split('"')[1] for x in f if 'FROM BOUQUET' in x)
					else:
						files.append(fname)
			for fname in files:
				if fname.partition(start)[2].startswith(('VOD', 'vod_-_')) or not os.path.isfile(os.path.join(ENIGMAPATH, fname)):
					continue
				with open(os.path.join(ENIGMAPATH, fname), encoding='utf-8') as f:
					for line in f:
						fields = line.rstrip('\n').split(':', 11)
						if line.startswith('#SERVICE') and len(fields) == 12 and fields[10]:
							channels.setdefault(':'.join(fields[:11]), fields[11])
		channels = [(service, title, epgmatch.get_key(epgmatch.split_country(title)[1])) for service, title in channels.items()]
		used = set()
		for keyword in keywords:
			if keyword.startswith('='):
				key = epgmatch.get_key(keyword[1:])
				found = [x for x in channels if x[2] == key]
			else:
				pattern = _get_keyword_pattern(keyword)
				found = [x for x in channels if pattern.search(x[1])]
			for service, title, _key in found:
				if service not in used:
					used.add(service)
					entries.append('{}:{}\n#DESCRIPTION {}\n'.format(service, title, title))
	if entries:
		write_file(path, '#NAME {}\n{}'.format(name or _('IPTV favourites'), ''.join(entries)))
		if not any(FAVOURITES_BOUQUET in line for line in index):
			if index and not index[-1].endswith('\n'):
				index[-1] += '\n'
			write_bouquet_index(index + [BOUQUET_LINE.format(FAVOURITES_BOUQUET)])
	else:
		write_bouquet_index([line for line in index if FAVOURITES_BOUQUET not in line])
		if os.path.isfile(path):
			os.remove(path)
	return len(entries)


class Config:
	"""The file with the settings of the providers"""

	# tag, attribute, kind of the value, comment
	FIELDS = (
		('name', 'name', 'text', 'Supplier Name'),
		('enabled', 'enabled', 'bool', 'Enable or disable the supplier (0 or 1)'),
		('settingslevel', 'settings_level', 'text', 'Setup mode of the plugin (simple or expert)'),
		('m3uurl', 'm3u_url', 'cdata', 'Extended M3U url'),
		('epgurl', 'epg_url', 'cdata', 'XMLTV EPG url'),
		('username', 'username', 'cdata', '(Optional) will replace USERNAME placeholder in urls'),
		('password', 'password', 'cdata', '(Optional) will replace PASSWORD placeholder in urls'),
		('providerupdate', 'provider_update_url', 'cdata', '(Optional) Provider update url'),
		('providerhideurls', 'provider_hide_urls', 'bool', '(Optional) Hide Provider urls in plugin'),
		('iptvtypes', 'iptv_types', 'bool', 'Change all TV streams to IPTV type (0 or 1)'),
		('streamtypetv', 'streamtype_tv', 'text', '(Optional) Custom TV stream type (e.g. 1, 4097, 5001 or 5002)'),
		('streamtypevod', 'streamtype_vod', 'text', '(Optional) Custom VOD stream type (e.g. 4097, 5001 or 5002)'),
		('multivod', 'multi_vod', 'bool', 'Split VOD into separate categories (0 or 1)'),
		('allbouquet', 'all_bouquet', 'bool', 'Create all channels bouquet (0 or 1)'),
		('picons', 'picons', 'bool', 'Automatically download Picons (0 or 1)'),
		('iconpath', 'icon_path', 'text', 'Location to store picons'),
		('xcludesref', 'sref_override', 'inverted', 'Disable service ref overriding from override.xml file (0 or 1)'),
		('bouqueturl', 'bouquet_url', 'cdata', '(Optional) url to download providers bouquet - to map custom service references'),
		('bouquetdownload', 'bouquet_download', 'bool', 'Download providers bouquet (uses default url) must have username and password set above - to map custom service references'),
		('bouquettop', 'bouquet_top', 'bool', 'Place IPTV bouquets at top (0 or 1)'),
		('epgoffset', 'epg_offset', 'number', 'Hours to add to the times of the EPG (e.g. -1 or 2)'),
		('xtreamapi', 'xtream_api', 'bool', 'Read the channels from the Xtream API instead of the m3u file (0 or 1)'),
		('bouquetfolder', 'bouquet_folder', 'bool', 'Put all bouquets of the supplier into one bouquet (0 or 1)'),
		('newbouquet', 'new_bouquet', 'bool', 'Create a bouquet with the new channels (0 or 1)'),
		('removeduplicates', 'remove_duplicates', 'bool', 'Remove channels with the same name in a bouquet (0 or 1)'),
		('qualityfilter', 'quality_filter', 'cdata', 'no_sd = no SD channel if the bouquet has it in HD, no_uhd = no UHD channels'),
		('excluderegex', 'exclude_regex', 'cdata', '(Optional) Remove live channels whose name matches this regular expression'),
		('dvbepg', 'dvb_epg', 'bool', 'Use the EPG and picon of the satellite channel with the same name (0 or 1)'),
		('epgmatch', 'epg_match', 'bool', 'Find the EPG of channels without a valid tvg-id by name (0 or 1)'),
		('epgcountries', 'epg_countries', 'cdata', '(Optional) Countries of the own satellite channels and the EPG, e.g. DE, AT'),
		('cleannames', 'clean_names', 'text', 'Remove from the names of the channels: country, quality or all'),
		('namerules', 'name_rules', 'cdata', '(Optional) Replace text in the names: regular expression=>new text;;regular expression=>new text'),
		('lastproviderupdate', 'last_provider_update', 'number', 'Internal use'),
	)

	def __init__(self):
		self.providers = OrderedDict()

	@staticmethod
	def get_path():
		return os.path.join(CFGPATH, 'config.xml')

	def is_name_used(self, name, provider=None):
		"""Has another provider this name or one that gives the same file names?"""
		file_name = get_safe_filename(name)
		return any(x is not provider and (x.name == name or file_name and x.get_file_name() == file_name) for x in self.providers.values())

	def save_provider(self, provider):
		"""Add a provider or change its name, the order stays the same"""
		providers = list(self.providers.values())
		if not any(x is provider for x in providers):
			providers.append(provider)
		self.providers = OrderedDict((x.name, x) for x in providers)
		self.write_config()

	def make_default_config(self, configfile=None):
		"""Write an example for the command line"""
		for num, name in enumerate(('Supplier Name 1', 'Supplier Name')):
			provider = ProviderConfig()
			provider.name = name
			provider.enabled = not num
			provider.m3u_url = 'http://address.yourprovider.com:80/get.php?username=USERNAME&password=PASSWORD&type=m3u_plus&output=ts'
			provider.epg_url = 'http://address.yourprovider.com:80/xmltv.php?username=USERNAME&password=PASSWORD'
			provider.all_bouquet = True
			provider.icon_path = PICONSPATH
			self.providers[name] = provider
		self.write_config(configfile)

	def read_config(self, configfile=None):
		"""Read the providers, there are none without a file"""
		self.providers = OrderedDict()
		configfile = configfile or self.get_path()
		if not os.path.isfile(configfile):
			return
		try:
			root = ET.parse(configfile).getroot()
		except (OSError, ET.ParseError) as e:
			print('[e2m3u2b] config.xml is damaged: ', e, file=log)
			# it would be replaced as soon as a provider is added
			if not os.path.isfile(configfile + '.damaged'):
				shutil.copyfile(configfile, configfile + '.damaged')
			return
		for node in root.iter('supplier'):
			provider = ProviderConfig()
			for tag, attribute, kind, _comment in self.FIELDS:
				child = node.find(tag)
				if child is None:
					continue
				value = (child.text or '').strip()
				if kind == 'bool':
					value = value == '1'
				elif kind == 'inverted':
					value = value == '0'
				elif kind == 'number':
					value = to_int(value)
				setattr(provider, attribute, value)
			if provider.name:
				provider.num = len(self.providers)
				self.providers[provider.name] = provider

	def write_config(self, configfile=None):
		"""Write the providers in a form that is easy to edit, also with Windows"""
		configfile = configfile or self.get_path()
		if not self.providers:
			if os.path.isfile(configfile):
				os.remove(configfile)
			return
		lines = CONFIG_HELP.split('\n') + ['<config>']
		for provider in self.providers.values():
			lines.append('  <supplier>')
			for tag, attribute, kind, comment in self.FIELDS:
				value = getattr(provider, attribute)
				if kind in ('bool', 'inverted'):
					value = '1' if bool(value) == (kind == 'bool') else '0'
				else:
					value = '' if value is None else str(value)
					value = cdata(value) if kind == 'cdata' else xml_escape(value)
				lines.append('    <{0}>{1}</{0}><!-- {2} -->'.format(tag, value, comment))
			lines.append('  </supplier>')
		os.makedirs(os.path.dirname(configfile), exist_ok=True)
		write_file(configfile, '\r\n'.join(lines + ['</config>', '']))


def get_arguments():
	"""Arguments of the command line, the names are the ones of ProviderConfig"""
	parser = ArgumentParser(description=__doc__, formatter_class=RawDescriptionHelpFormatter,
							epilog='Without a playlist all providers of {} are updated.'.format(Config.get_path()))
	parser.add_argument('-m', '--m3uurl', dest='m3u_url', help='URL to download m3u data from')
	parser.add_argument('-e', '--epgurl', dest='epg_url', help='URL source for XML TV epg data sources')
	parser.add_argument('-n', '--providername', dest='name', help='Host IPTV provider name (e.g. FAB/EPIC)')
	parser.add_argument('-u', '--username', help='Your IPTV username')
	parser.add_argument('-p', '--password', help='Your IPTV password')
	parser.add_argument('-i', '--iptvtypes', dest='iptv_types', action='store_true', help='Treat all stream references as IPTV stream type. (required for some enigma boxes)')
	parser.add_argument('-sttv', '--streamtype_tv', type=int, help='Stream type for TV (e.g. 1, 4097, 5001 or 5002) overrides iptvtypes')
	parser.add_argument('-stvod', '--streamtype_vod', type=int, help='Stream type for VOD (e.g. 4097, 5001 or 5002) overrides iptvtypes')
	parser.add_argument('-M', '--multivod', dest='multi_vod', action='store_true', help='Create multiple VOD bouquets rather single VOD bouquet')
	parser.add_argument('-a', '--allbouquet', dest='all_bouquet', action='store_true', help='Create all channels bouquet')
	parser.add_argument('-P', '--picons', action='store_true', help='Automatically download of Picons, this option will slow the execution')
	parser.add_argument('-q', '--iconpath', dest='icon_path', help='Option path to store picons, if not supplied defaults to {}'.format(PICONSPATH))
	parser.add_argument('-xs', '--xcludesref', dest='sref_override', action='store_false', help='Disable service ref overriding from override.xml file')
	parser.add_argument('-b', '--bouqueturl', dest='bouquet_url', help='URL to download providers bouquet - to map custom service references')
	parser.add_argument('-bd', '--bouquetdownload', dest='bouquet_download', action='store_true', help='Download providers bouquet (use default url) - to map custom service references')
	parser.add_argument('-bt', '--bouquettop', dest='bouquet_top', action='store_true', help='Place IPTV bouquets at top')
	parser.add_argument('-U', '--uninstall', action='store_true', help='Uninstall all changes made by this script')
	return parser.parse_args()


def main():
	"""Command line: python3 /usr/lib/enigma2/python/Plugins/Extensions/E2m3u2bouquet/e2m3u2bouquet.py --help"""
	args = get_arguments()
	if args.uninstall:
		uninstaller()
		reload_bouquets()
		return 0

	config = Config()
	if args.m3u_url:
		provider = ProviderConfig()
		provider.__dict__.update((key, value) for key, value in vars(args).items() if key != 'uninstall')
		providers = [provider]
	else:
		config.read_config()
		if not config.providers and not os.path.isfile(config.get_path()):
			config.make_default_config()
			print('Please enter your providers in {} or use --help'.format(config.get_path()))
			return 1
		providers = [x for x in config.providers.values() if x.enabled and not x.name.startswith('Supplier Name')]

	failed = False
	changed = False
	for provider_config in providers:
		provider = Provider(provider_config)
		try:
			changed = provider.provider_update() or changed
			provider.process_provider()
		except Exception as e:  # go on with the next provider
			failed = True
			print('{} failed: {}: {}'.format(provider_config.name, type(e).__name__, e), file=sys.stderr)
	if changed:
		config.write_config()
	reload_bouquets()
	return int(failed or bool(Status.warnings) or not providers)


if __name__ == "__main__":
	sys.exit(main())
