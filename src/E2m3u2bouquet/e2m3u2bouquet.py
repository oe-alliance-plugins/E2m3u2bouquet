#!/usr/bin/env python3

"""
e2m3u2bouquet.e2m3u2bouquet -- Enigma2 IPTV m3u to bouquet parser

@author:     Dave Sully, Doug Mackay
@copyright:  2017 All rights reserved.
@license:    GNU GENERAL PUBLIC LICENSE version 3
@deffield    updated: Updated
"""
import time
import sys
import os
import errno
import json
import re
import unicodedata
import datetime
import io
import tempfile
import threading
import hashlib
import queue
import socket
from PIL import Image
from collections import OrderedDict
import xml.etree.ElementTree as ET
try:
	from enigma import eDVBDB
except ImportError:
	eDVBDB = None
from argparse import ArgumentParser
from argparse import RawDescriptionHelpFormatter
from xml.sax.saxutils import escape, unescape
#from Components.config import config
from urllib.parse import urlparse, quote, unquote, parse_qs, quote_plus

import requests

try:
	from . import __version__, epgmatch
except ImportError:  # started from the command line
	import epgmatch
	__version__ = 'command line'

__all__ = []
__date__ = '2017-06-04'
__updated__ = '2026-12-22'

DEBUG = 0

#DEBUG = config.plugins.e2m3u2b.debug.value
#def debugNotifier(configElement):
#    global DEBUG
#    DEBUG = configElement.value
#config.plugins.e2m3u2b.debug.addNotifier(debugNotifier, initial_call=False)

TESTRUN = 0

ENIGMAPATH = '/etc/enigma2/'
EPGIMPORTPATH = '/etc/epgimport/'
CFGPATH = os.path.join(ENIGMAPATH, 'e2m3u2bouquet/')
PICONSPATH = '/usr/share/enigma2/picon/'
IMPORTED = False
PLACEHOLDER_SERVICE = '#SERVICE 1:832:d:0:0:0:0:0:0:0:'

myheaders = {
	'User-Agent': 'Mozilla/5.0 (Windows NT 6.1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/60.0.3112.113 Safari/537.36',
}

# seconds to connect and to wait for data: some providers need long to create the playlist
DOWNLOAD_TIMEOUT = (10, 120)
PICON_TIMEOUT = (5, 15)
PICON_THREADS = 8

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

FAVOURITES_BOUQUET = 'userbouquet.suls_iptv_.favourites.tv'  # no provider name contains a dot


class CLIError(Exception):
	"""Generic exception to raise and log different fatal errors."""

	def __init__(self, msg):
		super().__init__(msg)
		self.msg = "E: %s" % msg

	def __str__(self):
		return self.msg


def display_welcome():
	print('\n********************************')
	print('Starting Enigma2 IPTV bouquets v{}'.format(__version__))
	print(str(datetime.datetime.now()))
	print("********************************\n")


def display_end_msg():
	print("\n********************************")
	print("Enigma2 IPTV bouquets created ! ")
	print("********************************")
	print("\nTo enable EPG data")
	print("Please open EPG-Importer plugin.. ")
	print("Select sources and enable the new IPTV source")
	print("(will be listed as under 'IPTV Bouquet Maker - E2m3u2bouquet')")
	print("Save the selected sources, press yellow button to start manual import")
	print("You can then set EPG-Importer to automatically import the EPG every day")


def make_config_folder():
	"""create config folder if it doesn't exist
	"""
	try:
		os.makedirs(CFGPATH)
	except OSError as e:  # race condition guard
		if e.errno != errno.EEXIST:
			raise


def uninstaller():
	"""Clean up routine to remove any previously made changes
	"""
	print('----Running uninstall----')
	try:
		# Bouquets
		print('Removing old IPTV bouquets...')
		for fname in os.listdir(ENIGMAPATH):
			if 'userbouquet.suls_iptv_' in fname:
				os.remove(os.path.join(ENIGMAPATH, fname))
			elif 'bouquets.tv.bak' in fname:
				os.remove(os.path.join(ENIGMAPATH, fname))
		# Custom Channels and sources
		print('Removing IPTV custom channels...')
		if os.path.isdir(EPGIMPORTPATH):
			for fname in os.listdir(EPGIMPORTPATH):
				if 'suls_iptv_' in fname:
					os.remove(os.path.join(EPGIMPORTPATH, fname))
		# bouquets.tv
		print('Removing IPTV bouquets from bouquets.tv...')
		write_bouquet_index([line for line in read_bouquet_index() if '.suls_iptv_' not in line])
		# the next playlist may have any size
		if os.path.isdir(CFGPATH):
			for fname in os.listdir(CFGPATH):
				if fname.endswith('-state.json'):
					os.remove(os.path.join(CFGPATH, fname))
	except Exception:
		print('Unable to uninstall')
		raise
	print('----Uninstall complete----')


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
	config_file = os.path.join(CFGPATH, 'config.xml')
	providers = Config()
	if os.path.isfile(config_file):
		providers.read_config(config_file)
	return [get_safe_filename(x.name, 'provider{}'.format(x.num)) for x in providers.providers.values()]


def is_provider_bouquet(text, name, names):
	"""Is this the file name or the index line of a bouquet of the provider? "Sky" and "Sky 2" start the same"""
	_start, found, rest = text.partition('userbouquet.suls_iptv_')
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
			return line.replace('userbouquet.suls_iptv_' + old, 'userbouquet.suls_iptv_' + new, 1)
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
	"""Return the title override if set else the title
	"""
	if cat in category_options:
		return category_options[cat]['nameOverride'] if category_options[cat].get('nameOverride', False) else cat
	return cat


def get_service_title(channel):
	"""Return the title override if set else the title
	"""
	return channel.get('nameOverride') or channel.get('title') or channel['stream-name']


def reload_bouquets():
	if not TESTRUN:
		print("\n----Reloading bouquets----")
		if eDVBDB:
			eDVBDB.getInstance().reloadBouquets()
			print("bouquets reloaded...")
		else:
			os.system("wget -qO - http://127.0.0.1/web/servicelistreload?mode=2 > /dev/null 2>&1 &")
			print("bouquets reloaded...")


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
	return escape(string, {'"': '&quot;', "'": "&apos;"})


def xml_unescape(string):
	"""Some playlists contain names and links that are already escaped for xml"""
	return unescape(string, {'&quot;': '"', '&apos;': "'", '&#39;': "'"})


def xml_safe_comment(string):
	"""Can't have -- in xml comments"""
	return string.replace('--', '- - ')


def get_safe_filename(filename, fallback=''):
	"""Convert filename to safe filename
	"""
	name = filename.replace(" ", "_").replace("/", "_")
	name = unicodedata.normalize('NFKD', name).encode('ASCII', 'ignore').decode()
	return re.sub('[^a-z0-9-_]', '', name.lower()) or fallback


class Status:
	is_running = False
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


class Provider:
	def __init__(self, config):
		self._panel_bouquet_file = ''
		self._panel_bouquet = {}
		self._m3u_file = None
		self._m3u_is_temp = False
		self._playlist_epg_urls = []
		self._category_order = []
		self._category_options = {}
		self._dictchannels = OrderedDict()
		self._xmltv_sources_list = None
		self._bouquet_files = set()
		self.accept_short_playlist = False
		self.config = config

	def _download_picon_file(self, channel):
		logo_url = channel['tvg-logo']
		if logo_url:
			if not logo_url.startswith('http'):
				logo_url = 'http://{}'.format(logo_url)
			piconname = self._get_picon_name(channel)
			picon_file_path = os.path.join(self.config.icon_path, piconname)
			# .None: marker of a failed download
			existingpicon = any(os.path.isfile(picon_file_path + ext) for ext in ('.png', '.None', ''))

			if not existingpicon:
				if DEBUG:
					print("Picon file doesn't exist downloading")
					print('PiconURL: {}'.format(logo_url))
				else:
					# Output some kind of progress indicator
					if not IMPORTED:
						# don't output when called from the plugin
						sys.stdout.write('.')
						sys.stdout.flush()
				try:
					r = requests.get(logo_url, headers=myheaders, allow_redirects=True, timeout=PICON_TIMEOUT)
					if r.status_code == 200 and r.headers['Content-Type'].split(';')[0].lower().startswith("image/"):
						with open(picon_file_path, 'wb') as f:
							f.write(r.content)
					else:
						if DEBUG:
							print('Download Picon - not an image, skipping')
						self._picon_create_empty(picon_file_path)
						return
				except Exception as e:
					if DEBUG:
						print('Download picon error', e)
					self._picon_create_empty(picon_file_path)
					return
				self._picon_post_processing(picon_file_path)

	def _picon_create_empty(self, picon_file_path):
		"""
		create an empty picon so that we don't retry this picon
		"""
		open(picon_file_path + '.None', 'a').close()

	def _picon_post_processing(self, picon_file_path):
		"""Check type of image received and convert to png
		if necessary
		"""
		# get image type
		try:
			with Image.open(picon_file_path) as image:
				ext = ".{}".format(image.format.lower())
		except Exception as e:
			if DEBUG:
				print('Picon post processing - not an image or no file', e, picon_file_path)
			self._picon_create_empty(picon_file_path)
			return
		# if image but not png convert to png
		if ext != '.png':
			if DEBUG:
				print('Converting Picon to png')
			try:
				Image.open(picon_file_path).save("{}.{}".format(picon_file_path, 'png'))
			except Exception as e:
				if DEBUG:
					print('Picon post processing - unable to convert image', e)
				self._picon_create_empty(picon_file_path)
				return
			try:
				# remove non png file
				os.remove(picon_file_path)
			except Exception as e:
				if DEBUG:
					print('Picon post processing - unable to remove non png file', e)
				return
		else:
			# rename to correct extension
			try:
				os.rename(picon_file_path, "{}{}".format(picon_file_path, ext))
			except Exception as e:
				if DEBUG:
					print('Picon post processing - unable to rename file ', e)

	def _get_picon_name(self, channel):
		"""Convert the service name to a Picon Service Name
		"""
		name = unicodedata.normalize('NFKD', get_service_title(channel)).encode('ASCII', 'ignore').decode()
		name = re.sub(r'[\W]', '', name.replace('&', 'and').replace('+', 'plus').replace('*', 'star').lower())
		if not name:
			# use SRP instead of SNP if name can't be used
			name = channel['serviceRef'].replace(':', '_').upper()
		return name

	def _parse_panel_bouquet(self):
		"""Check providers bouquet for custom service references
		"""

		if os.path.isfile(self._panel_bouquet_file):
			with open(self._panel_bouquet_file, "r", encoding='utf-8', errors='ignore') as f:
				for line in f:
					if '#SERVICE' in line:
						# get service ref values we need (dict value) and stream file (dict key)
						service = line.strip().split(':')
						if len(service) == 11:
							pos = service[10].rfind('/')
							if pos != -1 and (pos + 1 != len(service[10])):
								key = service[10][pos + 1:]
								value = ':'.join((service[1], service[2], service[3], service[4], service[5],
												service[6], service[7], service[8], service[9]))
								if value != '0:1:0:0:0:0:0:0:0':
									# only add to dict if a custom service id is present
									self._panel_bouquet[key] = value
			if not DEBUG:
				# remove panel bouquet file
				os.remove(self._panel_bouquet_file)

	@staticmethod
	def _new_service():
		return {'tvg-id': '', 'tvg-name': '', 'tvg-logo': '', 'group-title': '', 'stream-name': '',
				'category_type': 'live', 'has_archive': False,
				'stream-url': '', 'enabled': True, 'nameOverride': '', 'categoryOverride': '',
				'serviceRef': '', 'serviceRefOverride': False
				}

	def _set_streamtypes_vodcats(self, service_dict):
		"""Set the stream types and VOD categories
		"""
		parsed_stream_url = urlparse(service_dict['stream-url'])
		root, ext = os.path.splitext(parsed_stream_url.path)

		# check for vod streams ending .*.m3u8 e.g. 2345.mp4.m3u8
		is_m3u8_vod = re.search(r'\.[^/]+\.m3u8$', parsed_stream_url.path)

		if (parsed_stream_url.path.endswith('ts') or parsed_stream_url.path.endswith('.m3u8')) \
				or not ext \
				and not is_m3u8_vod:
			self._set_stream_type(service_dict, False)
		else:
			service_dict['group-title'] = "VOD - {}".format(service_dict['group-title'])
			self._set_stream_type(service_dict, True)

	def _set_stream_type(self, service_dict, is_vod):
		if is_vod:
			service_dict['category_type'] = 'vod'
			service_dict['stream-type'] = '4097' if not self.config.streamtype_vod else str(self.config.streamtype_vod)
		else:
			service_dict['stream-type'] = '4097' if self.config.iptv_types else '1'
			if self.config.streamtype_tv:
				# Set custom TV stream type if supplied - this overrides all_iptv_stream_types
				service_dict['stream-type'] = str(self.config.streamtype_tv)

	def _parse_map_bouquet_xml(self):
		"""Check for bouquets within mapping override file and applies if found
		"""
		category_order = []
		mapping_file = self._get_mapping_file()
		if mapping_file:
			self._update_status('----Parsing custom bouquet order----')
			print('\n{}'.format(Status.message))

			try:
				tree = ET.ElementTree(file=mapping_file)
				for node in tree.findall(".//category"):
					dictoption = {}

					category = node.attrib.get('name')
					cat_title_override = node.attrib.get('nameOverride', '')
					dictoption['nameOverride'] = cat_title_override
					dictoption['enabled'] = node.attrib.get('enabled', True) == 'true'
					dictoption['override'] = True
					category_order.append(category)

					# If this category is marked as custom and doesn't exist in self._dictchannels then add
					is_custom_category = node.attrib.get('customCategory', False) == 'true'
					if is_custom_category:
						dictoption['customCategory'] = True
						if category not in self._dictchannels:
							self._dictchannels[category] = []

					self._category_options[category] = dictoption

				self._update_status('custom bouquet order applied...')
				print(Status.message)
			except Exception:
				msg = 'Corrupt override.xml file'
				print(msg)
				if DEBUG:
					raise

		return category_order

	def _set_category_type(self):
		"""set category type (live/vod)
		"""
		for cat in self._category_order:
			if cat != 'VOD':
				if self._dictchannels.get(cat):
					if self._category_options.get(cat) is None:
						dictoption = {'nameOverride': '', 'enabled': True, 'customCategory': False,
									type: 'live'}
						self._category_options[cat] = dictoption
					# set category type (live/vod) to same as first stream in cat
					self._category_options[cat]["type"] = self._dictchannels[cat][0].get("category_type", "live")
			else:
				if self._category_options.get(cat) is None:
					dictoption = {'nameOverride': '', 'enabled': True, 'customCategory': False,
								type: 'vod'}
					self._category_options[cat] = dictoption

	def _parse_map_channels_xml(self):
		"""Check for channels within mapping override file and apply if found
		"""
		mapping_file = self._get_mapping_file()
		if mapping_file:
			self._update_status('----Parsing custom channel order, please be patient----')
			print('\n{}'.format(Status.message))

			try:
				tree = ET.ElementTree(file=mapping_file)
				if tree.find('.//channel') is None:  # only bouquets, e.g. from the selection screen
					return
				i = 0
				for cat in self._dictchannels:
					if self._category_options[cat].get('type', 'live') == 'live':
						# Only override live (not vod) streams
						sortedchannels = []
						listchannels = []

						# find channels that are to be moved to this category (categoryOverride)
						for node in tree.findall('.//channel[@categoryOverride="{}"]'.format(cat)):
							node_name = node.attrib.get('name')
							category = node.attrib.get('category')
							channel_index = None

							# get index of channel in the current category
							try:
								channel_index = next((self._dictchannels[category].index(item) for item in self._dictchannels[category]
													if item['stream-name'] == node_name), None)
							except KeyError:
								pass

							if channel_index is not None:
								# remove from existing category and add to new
								self._dictchannels[cat].append(self._dictchannels[category].pop(channel_index))

						for x in self._dictchannels[cat]:
							listchannels.append(x['stream-name'])

						for node in tree.findall('.//channel[@category="{}"]'.format(cat)):
							# Check for placeholders, give unique name, insert into sorted channels and dictchannels[cat]
							node_name = node.attrib.get('name')

							if node_name == 'placeholder':
								node_name = 'placeholder_' + str(i)
								listchannels.append(node_name)
								self._dictchannels[cat].append({'stream-name': node_name})
								i += 1
							sortedchannels.append(node_name)

						sortedchannels.extend(listchannels)
						# remove duplicates, keep order
						listchannels = OrderedDict((x, True) for x in sortedchannels).keys()

						# sort the channels by new order
						channel_order_dict = {channel: index for index, channel in enumerate(listchannels)}
						self._dictchannels[cat].sort(key=lambda x: channel_order_dict[x['stream-name']])
				self._update_status('custom channel order applied...')
				print(Status.message)

				# apply overrides
				channel_nodes = tree.iter('channel')
				for override_channel in channel_nodes:
					name = override_channel.attrib.get('name')
					category = override_channel.attrib.get('category')
					category_override = override_channel.attrib.get('categoryOverride')
					channel_index = None
					channels_list = None

					if category_override:
						# check if the channel has been moved to the new category
						try:
							channel_index = next((self._dictchannels[category_override].index(item) for item in self._dictchannels[category_override]
											if item['stream-name'] == name), None)
						except KeyError:
							pass

					if category_override and channel_index is not None:
						channels_list = self._dictchannels.get(category_override)
					else:
						channels_list = self._dictchannels.get(category)

					if channels_list is not None and name != 'placeholder':
						for x in channels_list:
							if x['stream-name'] == name:
								if override_channel.attrib.get('enabled') == 'false':
									x['enabled'] = False
								x['nameOverride'] = override_channel.attrib.get('nameOverride', '')
								x['categoryOverride'] = override_channel.attrib.get('categoryOverride', '')
								# default to current values if attribute doesn't exist
								tvg_id = override_channel.attrib.get('tvg-id', x['tvg-id'])
								x['tvg-id-override'] = tvg_id != x['tvg-id']
								x['tvg-id'] = tvg_id
								if override_channel.attrib.get('serviceRef', None) and self.config.sref_override:
									x['serviceRef'] = override_channel.attrib.get('serviceRef', x['serviceRef'])
									x['serviceRefOverride'] = True
								# streamUrl no longer output to xml file but we still check and process it
								x['stream-url'] = override_channel.attrib.get('streamUrl', x['stream-url'])
								clear_stream_url = override_channel.attrib.get('clearStreamUrl') == 'true'
								if clear_stream_url:
									x['stream-url'] = ''
								break
				self._update_status('custom overrides applied...')
				print(Status.message)
			except Exception:
				msg = 'Corrupt override.xml file'
				print(msg)
				if DEBUG:
					raise

	def _get_mapping_file(self):
		mapping_file = None
		provider_safe_filename = self._get_safe_provider_filename()
		search_path = [os.path.join(CFGPATH, provider_safe_filename + '-sort-override.xml'),
					os.path.join(os.getcwd(), provider_safe_filename + '-sort-override.xml')]
		for path in search_path:
			if os.path.isfile(path):
				mapping_file = path
				break
		return mapping_file

	def _save_bouquet_entry(self, f, channel):
		"""Add service to bouquet file
		"""
		if not channel['stream-name'].startswith('placeholder_'):
			title = get_service_title(channel)
			url = channel['stream-url']
			if url and channel.get('http-headers') and '#' not in url:
				url = '{}#{}'.format(url, channel['http-headers'])
			f.write("#SERVICE {}:{}:{}\n".format(channel['serviceRef'], quote(url), title))
			f.write("#DESCRIPTION {}\n".format(title))
		else:
			f.write('{}\n'.format(PLACEHOLDER_SERVICE))

	def _get_bouquet_index_name(self, cat_filename, provider_filename):
		return ('#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.suls_iptv_{}_{}.tv" ORDER BY bouquet\n'
				.format(provider_filename, cat_filename))

	def _save_bouquet_index_entries(self, iptv_bouquets):
		"""Add to the main bouquets.tv file
		"""
		if iptv_bouquets:
			current_bouquets = self._get_current_bouquet_indexes()
			if self.config.bouquet_top:
				bouquets = iptv_bouquets + current_bouquets
			else:
				bouquets = current_bouquets + iptv_bouquets
			write_bouquet_index(['#NAME Bouquets (TV)\n'] + bouquets)

	def _get_current_bouquet_indexes(self):
		"""Get all the bouquet indexes except this provider
		"""
		name = self._get_safe_provider_filename()
		names = get_provider_names()
		return [line if line.endswith('\n') else line + '\n' for line in read_bouquet_index()
				if not line.startswith('#NAME') and not is_provider_bouquet(line, name, names)]

	def _open_bouquet(self, path):
		"""Create a bouquet file and remember that it is in use"""
		self._bouquet_files.add(os.path.basename(path))
		return open(path, 'w', encoding='utf-8')

	def _remove_old_bouquets(self):
		"""Remove the bouquets of earlier updates that no longer exist"""
		name = self._get_safe_provider_filename()
		names = get_provider_names()
		for fname in os.listdir(ENIGMAPATH):
			if is_provider_bouquet(fname, name, names) and fname not in self._bouquet_files:
				os.remove(os.path.join(ENIGMAPATH, fname))

	def _create_all_channels_bouquet(self):
		"""Create the Enigma2 all channels bouquet
		"""
		self._update_status('----Creating all channels bouquet----')
		print('\n{}'.format(Status.message))

		bouquet_indexes = []
		provider_filename = self._get_safe_provider_filename()
		bouquet_name = '{} All Channels'.format(provider_filename)
		cat_filename = get_safe_filename(bouquet_name)

		# create file
		bouquet_filepath = os.path.join(ENIGMAPATH, 'userbouquet.suls_iptv_{}_{}.tv'
										.format(provider_filename, cat_filename))
		if DEBUG:
			print("Creating: {}".format(bouquet_filepath))

		with self._open_bouquet(bouquet_filepath) as f:
			f.write('#NAME {} - {}\n'.format(self.config.name, bouquet_name))

			# write place holder channels (for channel numbering)
			for i in range(100):
				f.write('{}\n'.format(PLACEHOLDER_SERVICE))
			channel_num = 1

			for cat in self._category_order:
				cat_enabled = False
				if self._category_options[cat].get('type', 'live') == 'live':
					cat_enabled = self._category_options.get(cat, {}).get('enabled', True)

				if cat in self._dictchannels and cat_enabled:
					cat_title = get_category_title(cat, self._category_options)
					# Insert group description placeholder in bouquet
					f.write("#SERVICE 1:64:0:0:0:0:0:0:0:0:\n")
					f.write("#DESCRIPTION {}\n".format(cat_title))
					for x in self._dictchannels[cat]:
						if x.get('enabled') or x['stream-name'].startswith('placeholder_'):
							self._save_bouquet_entry(f, x)
						channel_num += 1

					while (channel_num % 100) != 0:
						f.write('{}\n'.format(PLACEHOLDER_SERVICE))
						channel_num += 1

		# Add to bouquet index list
		bouquet_indexes.append(self._get_bouquet_index_name(cat_filename, provider_filename))
		self._update_status('all channels bouquet created ...')
		print(Status.message)
		return bouquet_indexes

	def _get_epg_feeds(self):
		"""Addresses of the EPG: the setting, else the ones of the playlist"""
		if self.config.epg_url:
			return [self.config.epg_url]
		if self._playlist_epg_urls:
			return self._playlist_epg_urls
		account = self._get_xtream_account()
		if account:
			return ['{}/xmltv.php?username={}&password={}'.format(account['server'], quote_plus(account['username']), quote_plus(account['password']))]
		if self.config.epg_url is None:  # command line without epg url
			return ["http://www.vuplus-community.net/rytec/rytecxmltv-UK.gz"]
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
		with open(source_filename, "w+", encoding='utf-8') as f:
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

	def _has_m3u_file(self):
		return self._m3u_file is not None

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
		Status.message = '{}: {}'.format(self.config.name, message)

	def _process_provider_update(self):
		"""Download provider update file from url"""
		updated = False

		path = tempfile.gettempdir()
		filename = os.path.join(path, 'provider-{}-update.txt'.format(self.config.name))
		self._update_status('----Downloading providers update file----')
		print('\n{}'.format(Status.message))
		print('provider update url = ', self.config.provider_update_url)
		try:
			r = requests.get(self.config.provider_update_url, headers=myheaders, allow_redirects=True, verify=False, timeout=DOWNLOAD_TIMEOUT)  # verify=False means user created ssl certificates will be accepted
			if r.status_code == 200:
				with open(filename, 'wb') as f:
					f.write(r.content)
		except Exception as e:
			print('[e2m3u2b] process_provider_update error. Type:', type(e).__name__)
			print('[e2m3u2b] process_provider_update error')

		if os.path.isfile(filename):
			try:
				with open(filename, 'r', encoding='utf-8') as f:
					line = f.readline().strip()
				if line:
					provider_tmp = {
						'name': line.split(',')[0],
						'm3u': line.split(',')[1],
						'epg': line.split(',')[2],
					}
					# check we have name and m3u values
					if provider_tmp.get('name') and provider_tmp.get('m3u'):
						old_name = self._get_safe_provider_filename()
						self.config.name = provider_tmp['name']
						rename_provider_files(old_name, self._get_safe_provider_filename())
						self.config.m3u_url = provider_tmp['m3u']
						self.config.epg_url = provider_tmp.get('epg', self.config.epg_url)
						self.config.last_provider_update = int(time.time())
						updated = True
			except IndexError:
				print('[e2m3u2b] _process_provider_update error unable to read providers update file')

			if not DEBUG:
				os.remove(filename)
		return updated

	def _get_safe_provider_filename(self):
		return get_safe_filename(self.config.name, 'provider{}'.format(self.config.num))

	def prepare_config(self):
		"""Fill in the defaults and the username and password of the urls"""
		# Set picon path
		if self.config.icon_path is None or TESTRUN == 1:
			self.config.icon_path = PICONSPATH
		if self.config.name is None:
			self.config.name = "E2m3u2Bouquet"

		# If no username or password supplied extract them from m3u_url
		if (self.config.username is None) or (self.config.password is None):
			self._extract_user_details_from_url()

		self.config.username = self.config.username or ''
		self.config.password = self.config.password or ''

		# Replace USERNAME & PASSWORD placeholders in urls
		self.config.m3u_url = self.config.m3u_url.replace('USERNAME', quote_plus(self.config.username)).replace('PASSWORD', quote_plus(self.config.password))
		if self.config.epg_url:
			self.config.epg_url = self.config.epg_url.replace('USERNAME', quote_plus(self.config.username)).replace('PASSWORD', quote_plus(self.config.password))
		if self.config.bouquet_download and self.config.bouquet_url:
			self.config.bouquet_url = self.config.bouquet_url.replace('USERNAME', quote_plus(self.config.username)).replace('PASSWORD', quote_plus(self.config.password))

		# get default provider bouquet download url if bouquet download set and no bouquet url given
		if self.config.bouquet_download and not self.config.bouquet_url:
			# set bouquet_url to default url
			pos = self.config.m3u_url.find('get.php')
			if pos != -1:
				self.config.bouquet_url = self.config.m3u_url[0:pos + 7] + '?username={}&password={}&type=dreambox&output=ts'.format(
					quote_plus(self.config.username), quote_plus(self.config.password))

	def load_channels(self):
		"""Read the channels from the Xtream API or the m3u file"""
		if self.config.xtream_api and self.load_xtream_channels():
			return

		# Download panel bouquet
		if self.config.bouquet_url:
			self.download_panel_bouquet()

		# Download m3u
		self.download_m3u()

		if self._has_m3u_file():
			# parse m3u file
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
			message = '{}: only {} instead of {} channels, the bouquets are not changed'.format(self.config.name, count, last)
			print('[e2m3u2b] {}'.format(message))
			Status.warnings.append(message)
		else:
			state.update(source=source, channels=count, short_since=0)
			plausible = True
		write_file(self._get_state_file(), json.dumps(state))
		return plausible

	def process_provider(self):
		self.prepare_config()
		self.load_channels()
		if not self._dictchannels:
			Status.warnings.append('{}: no channels, the bouquets are not changed'.format(self.config.name))
			return
		if not self._is_playlist_plausible():
			return
		self.filter_channels()

		if self._dictchannels:
			self.parse_data()

			self.parse_map_xmltvsources_xml()
			# save xml mapping - should be after m3u parsing
			self.save_map_xml()
			self.clean_channel_names()
			self.match_epg()

			# Download picons
			if self.config.picons:
				self.download_picons()
			# Create bouquet files
			self.create_bouquets()
			# Now create custom channels for each bouquet
			self._update_status('----Creating EPG-Importer config ----')
			print('\n{}'.format(Status.message))
			self.create_epgimporter_config()
			self._update_status('EPG-Importer config created...')
			print(Status.message)

	def provider_update(self):
		if self.config.provider_update_url and self.config.username and self.config.password:
			return self._process_provider_update()
		return False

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
				print('[e2m3u2b] Xtream API error: ', type(e).__name__)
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
		self._update_status('----Reading channels from the Xtream API----')
		print('\n{}'.format(Status.message))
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
			print('[e2m3u2b] Xtream API error, the m3u file is used: ', type(e).__name__)
			return False
		channels = OrderedDict((title, streams) for title, streams in channels.items() if streams)
		if not channels:
			print('[e2m3u2b] no channels from the Xtream API, the m3u file is used')
			return False
		self._dictchannels = channels
		self._panel_bouquet = panel_bouquet
		return True

	def download_m3u(self):
		"""Download m3u file from url"""
		self._m3u_file = None
		self._m3u_is_temp = False
		local_path = get_local_path(self.config.m3u_url)
		if local_path:
			if os.path.isfile(local_path):
				self._m3u_file = local_path
			else:
				self._update_status('m3u file not found: {}'.format(local_path))
				print(Status.message)
			return

		self._update_status('----Downloading m3u file----')

		print("\n{}".format(Status.message))
		if DEBUG:
			print("m3uurl = {}".format(self.config.m3u_url))
		handle, filename = tempfile.mkstemp(prefix='e2m3u2bouquet', suffix='.m3u')
		downloaded = False
		with os.fdopen(handle, 'wb') as f:
			try:
				with requests.get(self.config.m3u_url, headers=myheaders, allow_redirects=True, timeout=DOWNLOAD_TIMEOUT, stream=True) as r:
					print("[e2m3u2Bouquet] status code=%s" % r.status_code)
					if r.status_code == 200:
						for chunk in r.iter_content(65536):
							f.write(chunk)
						length = to_int(r.headers.get('Content-Length'))
						downloaded = r.raw.tell() >= length
						if not downloaded:
							print('[e2m3u2b] m3u download incomplete: {} of {} bytes'.format(r.raw.tell(), length))
			except Exception as e:
				print('[e2m3u2b] m3u download error: ', type(e).__name__)
		if downloaded:
			self._m3u_file = filename
			self._m3u_is_temp = True
		else:
			os.remove(filename)
			self._update_status('Unable to download m3u file from url')
			print(Status.message)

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
		"""core parsing routine"""
		# Extract and generate the following items from the m3u
		# tvg-id
		# tvg-name
		# tvg-logo
		# group-title
		# stream-name
		# stream-url

		self._update_status('----Parsing m3u file----')
		print('\n{}'.format(Status.message))
		try:
			if not os.path.getsize(self._m3u_file):
				msg = 'M3U file is empty. Check username & password'
				print(msg)
				if DEBUG:
					raise Exception(msg)
		except Exception as e:
			print(e)
			if DEBUG:
				raise

		service_dict = {}
		valid_services_found = False
		service_valid = False
		service_pending = False  # between the #EXTINF line and the url
		vlc_options = {}

		with open_playlist(self._m3u_file) as f:
			for line in f:
				if line.startswith('#EXTGRP:'):  # group of the current service, group-title has priority
					group = xml_unescape(line[8:].strip())
					if service_pending and group and service_dict['group-title'] in ('', 'None'):
						service_dict['group-title'] = group
						service_valid = True
						valid_services_found = True
					continue
				elif line.startswith('#EXTVLCOPT:'):
					name, _sep, value = line[11:].partition('=')
					vlc_options[name.strip().lower()] = value.strip()
					continue
				elif 'EXTM3U' in line:
					self._parse_m3u_header(line)
					continue
				elif (line.startswith('#') and not line.startswith('#EXTINF')):  # comments we are not interested
					continue
				elif 'EXTINF:' in line:  # Info line - work out group and output the line
					service_valid = False
					service_pending = True
					service_dict = self._new_service()
					if line.find('tvg-') == -1 and line.find('group-') == -1:
						# only used if an #EXTGRP line follows
						name = line.rpartition('",')[2] if '",' in line else line.partition(',')[2]
						service_dict['stream-name'] = xml_unescape(name.strip())
						if DEBUG:
							msg = "No extended playlist info found for this service'"
							print(msg)
						continue
					elif not valid_services_found:
						valid_services_found = True

					channel = line.split('"')
					# strip unwanted info at start of line
					pos = channel[0].find(' ')
					channel[0] = channel[0][pos:]

					# loop through params and build dict
					for i in range(0, len(channel) - 2, 2):
						service_dict[channel[i].lower().strip(' =')] = xml_unescape(channel[i + 1])

					# Get the stream name from end of line (after comma)
					stream_name_pos = line.rfind('",')
					if stream_name_pos != -1:
						service_dict['stream-name'] = xml_unescape(line[stream_name_pos + 2:].strip())

					# Set default name for any blank groups
					if service_dict['group-title'] == '':
						service_dict['group-title'] = 'None'
					service_valid = True
				elif ('http:' in line or 'https:' in line or 'rtmp:' in line or 'rtsp:' in line) and service_valid is True:
					service_pending = False
					service_dict['stream-url'] = line.strip()
					service_dict['http-headers'] = self._get_http_headers(service_dict, vlc_options)
					vlc_options = {}
					self._set_streamtypes_vodcats(service_dict)

					if service_dict['group-title'] not in self._dictchannels:
						self._dictchannels[service_dict['group-title']] = [service_dict]
					else:
						self._dictchannels[service_dict['group-title']].append(service_dict)

			if not valid_services_found:
				msg = "No extended playlist info found. Check m3u url should be 'type=m3u_plus'"
				print(msg)
				if DEBUG:
					raise Exception(msg)

		if not DEBUG:
			# remove m3u file
			if self._m3u_is_temp and os.path.isfile(self._m3u_file):
				os.remove(self._m3u_file)

	@staticmethod
	def _get_quality(name):
		"""Return the name without the quality and the quality: 1 SD, 2 HD, 3 UHD"""
		return ''.join(x for x in epgmatch.QUALITY_ANY.sub(' ', name).lower() if x.isalnum() or x in '+&'), epgmatch.get_quality(name)

	def _get_live_channels(self):
		"""Return the channels of all live bouquets as lists"""
		return [[x for x in self._dictchannels[cat] if not x['stream-name'].startswith('placeholder_')]
				for cat in self._category_order if cat in self._dictchannels and self._category_options[cat].get('type', 'live') == 'live']

	def clean_channel_names(self):
		"""Shorten the names that are displayed. Everything else, e.g. the override file, uses the names of the playlist"""
		rules = []
		for rule in self.config.name_rules.split(';;'):
			pattern, _sep, replacement = rule.partition('=>')
			if pattern.strip():
				try:
					rules.append((re.compile(pattern.strip(), re.IGNORECASE), replacement.strip()))
				except re.error as e:
					print('[e2m3u2b] invalid rule for the names: ', e)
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
		self._update_status('----Reading the channels of the EPG----')
		print('\n{}'.format(Status.message))
		cache_file = os.path.join(CFGPATH, self._get_safe_provider_filename() + '-epg-channels.json')
		feeds = [[url] for url in self._get_epg_feeds()] + list((self._xmltv_sources_list or {}).values())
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
					print('[e2m3u2b] unable to read the channels of the EPG: ', type(e).__name__)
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
		print('[e2m3u2b] EPG of satellite channels: {dvb}, EPG found by name: {epg}'.format(**count))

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
				print('[e2m3u2b] Xtream API error, the m3u file is used: ', type(e).__name__)
				self._dictchannels.clear()
		if not self._dictchannels:
			self.download_m3u()
			if self._has_m3u_file():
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
			make_config_folder()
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
				print('[e2m3u2b] invalid channel filter: ', e)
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
		print('[e2m3u2b] channels removed by the filters: ', removed)

	def _sort_categories(self):
		"""Sort categories by custom order (if exists)"""
		sorted_categories = self._parse_map_bouquet_xml()
		self._category_order = list(self._dictchannels.keys())
		sorted_categories.extend(self._category_order)
		# remove duplicates, keep order
		self._category_order = list(OrderedDict((x, True) for x in sorted_categories).keys())
		self._set_category_type()

	def _move_vod_categories(self):
		"""Move all VOD categories to the position of the VOD placeholder or to the end"""
		vod_index = None
		if "VOD" in self._category_order:
			# if we have the vod category placeholder from the override use it otherwise
			# place at end
			vod_index = self._category_order.index("VOD")
		else:
			vod_index = len(self._category_order)

		if vod_index is not None:
			# move all VOD categories to VOD placeholder position or place at end
			vod_categories = list((cat for cat in self._category_order if self._category_options[cat].get('type', 'live') == 'vod'))
			if len(vod_categories):
				# remove the vod category(s) from current position
				self._category_order = [x for x in self._category_order if x not in vod_categories]
				# insert the vod category(s) at the placeholder / first pos
				self._category_order[vod_index:vod_index] = vod_categories
				try:
					self._category_order.remove("VOD")
				except ValueError:
					pass  # ignore exception

	def parse_data(self):
		self._sort_categories()

		# Check for and parse override map
		self._parse_map_channels_xml()

		# Add Service references

		used_keys = {}
		for cat in self._category_order:
			if cat in self._dictchannels:
				for x in self._dictchannels[cat]:
					if not x['stream-name'].startswith('placeholder_'):
						service_ids = self._get_service_ids(x, used_keys)
						if self._panel_bouquet and not x.get('serviceRefOverride'):
							# check if we have the panels custom service ref
							pos = x['stream-url'].rfind('/')
							if pos != -1 and (pos + 1 != len(x['stream-url'])):
								m3u_stream_file = x['stream-url'][pos + 1:]
								if m3u_stream_file in self._panel_bouquet:
									# have a match use the panels custom service ref
									x['serviceRef'] = "{}:{}".format(x['stream-type'],
																	self._panel_bouquet[m3u_stream_file])
									x['panel-ref'] = True
									continue
						if not x.get('serviceRefOverride'):
							# if service ref is not overridden in xml update
							x['serviceRef'] = "{}:0:1:{}:0:0:0:0".format(x['stream-type'], service_ids)
					else:
						x['serviceRef'] = PLACEHOLDER_SERVICE

		self._move_vod_categories()

		# Have a look at what we have
		if DEBUG and TESTRUN:
			datafile = open(os.path.join(CFGPATH, 'channels.debug'), "w+", encoding='utf-8')
			for cat in self._category_order:
				if cat in self._dictchannels:
					for line in self._dictchannels[cat]:
						linevals = ""
						for key, value in line.items():
							if isinstance(value, bool):
								linevals += str(value) + ":"
							else:
								linevals += value + ":"
						datafile.write("{}\n".format(linevals))
			datafile.close()

		self._update_status('Completed parsing data...')
		print(Status.message)

	def download_panel_bouquet(self):
		"""Download panel bouquet file from url
		"""
		path = tempfile.gettempdir()
		filename = os.path.join(path, 'userbouquet.panel.tv')
		self._update_status('---Downloading providers bouquet file----')
		print('\n{}'.format(Status.message))
		if DEBUG:
			print("bouqueturl = {}".format(self.config.bouquet_url))
		try:
			r = requests.get(self.config.bouquet_url, headers=myheaders, allow_redirects=True, timeout=DOWNLOAD_TIMEOUT)
			if r.status_code == 200:
				with open(filename, 'wb') as f:
					f.write(r.content)
		except Exception as e:
			print('[e2m3u2b] download providers panel bouquet file error. Type:', type(e).__name__)
			print('[e2m3u2b] download providers panel bouquet file error')
			if DEBUG:
				raise e
		self._panel_bouquet_file = filename
		self._parse_panel_bouquet()

	def download_picons(self):
		self._update_status('----Downloading Picon files, please be patient----')
		print('\n{}'.format(Status.message))
		print('If no Picons exist this will take a few minutes')
		try:
			os.makedirs(self.config.icon_path)
		except OSError as e:  # race condition guard
			if e.errno != errno.EEXIST:
				raise

		jobs = queue.Queue()
		names = set()
		for cat, channels in self._dictchannels.items():
			options = self._category_options[cat]
			# no Picons for VOD and disabled bouquets
			if options.get('type', 'live') == 'live' and options.get('enabled', True):
				for x in channels:
					if not x['stream-name'].startswith('placeholder_') and x['enabled'] and x['tvg-logo']:
						name = self._get_picon_name(x)
						if name not in names:  # two threads must not write the same file
							names.add(name)
							jobs.put(x)

		def worker():
			while True:
				try:
					channel = jobs.get_nowait()
				except queue.Empty:
					return
				try:
					self._download_picon_file(channel)
				except Exception as e:
					print('[e2m3u2b] picon error: ', type(e).__name__)
				self._update_status('----Downloading Picon files (%d/%d), please be patient----' % (len(names) - jobs.qsize(), len(names)))

		threads = [threading.Thread(target=worker) for _i in range(min(PICON_THREADS, len(names)))]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join()
		self._update_status('Picons download completed...')
		print('\n{}'.format(Status.message))
		print('Box will need restarted for Picons to show...')

	def parse_map_xmltvsources_xml(self):
		"""Check for a mapping override file and parses it if found
		"""
		self._xmltv_sources_list = {}
		mapping_file = self._get_mapping_file()
		if mapping_file:
			try:
				tree = ET.ElementTree(file=mapping_file)
				for group in tree.findall('.//xmltvextrasources/group'):
					group_name = group.attrib.get('id')
					urllist = []
					for url in group:
						urllist.append(url.text)
					self._xmltv_sources_list[group_name] = urllist
			except Exception:
				msg = 'Corrupt override.xml file'
				print(msg)
				if DEBUG:
					raise

	def save_map_xml(self):
		"""Create mapping file"""
		mappingfile = os.path.join(CFGPATH, self._get_safe_provider_filename() + '-sort-current.xml')
		indent = "  "
		vod_category_output = False

		if self._dictchannels:
			with open(mappingfile, "w", encoding='utf-8') as f:
				f.write('<!--\r\n')
				f.write('{} E2m3u2bouquet Custom mapping file\r\n'.format(indent))
				f.write('{} Rearrange bouquets or channels in the order you wish\r\n'.format(indent))
				f.write('{} Disable bouquets or channels by setting enabled to "false"\r\n'.format(indent))
				f.write('{} Map DVB EPG to IPTV by changing channel serviceRef attribute to match DVB service reference\r\n'.format(indent))
				f.write('{} Map XML EPG to different feed by changing channel tvg-id attribute\r\n'.format(indent))
				f.write('{} Rename this file as {}-sort-override.xml for changes to apply\r\n'.format(indent, self._get_safe_provider_filename()))
				f.write('-->\r\n')

				f.write('<mapping>\r\n')

				f.write('{}<xmltvextrasources>\r\n'.format(indent))
				if not self._xmltv_sources_list:
					# output example config
					f.write('{}<!-- Example Config\r\n'.format((2 * indent)))
					# UK - Freeview (xz)
					f.write('{}<group id="{}">\r\n'.format(2 * indent, 'UK - Freeview (xz)'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.xmltvepg.nl/rytecUK_Basic.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.ipservers.eu/epg_data/rytecUK_Basic.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.wanwizard.eu/rytecUK_Basic.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://91.121.106.172/~rytecepg/epg_data/rytecUK_Basic.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.vuplus-community.net/rytec/rytecUK_Basic.xz'))
					f.write('{}</group>\r\n'.format(2 * indent))
					# UK - FTA (xz)
					f.write('{}<group id="{}">\r\n'.format(2 * indent, 'UK - FTA (xz)'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.xmltvepg.nl/rytecUK_FTA.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.ipservers.eu/epg_data/rytecUK_FTA.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.wanwizard.eu/rytecUK_FTA.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://91.121.106.172/~rytecepg/epg_data/rytecUK_FTA.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.vuplus-community.net/rytec/rytecUK_FTA.xz'))
					f.write('{}</group>\r\n'.format(2 * indent))
					# UK - International (xz)
					f.write('{}<group id="{}">\r\n'.format(2 * indent, 'UK - International (xz)'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.xmltvepg.nl/rytecUK_int.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://rytecepg.ipservers.eu/epg_data/rytecUK_int.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.wanwizard.eu/rytecUK_int.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://91.121.106.172/~rytecepg/epg_data/rytecUK_int.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://www.vuplus-community.net/rytec/rytecUK_int.xz'))
					f.write('{}</group>\r\n'.format(2 * indent))
					# UK - Sky Live (xz)
					f.write('{}<group id="{}">\r\n'.format(2 * indent, 'UK - Sky Live (xz)'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.xmltvepg.nl/rytecUK_SkyLive.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://rytecepg.ipservers.eu/epg_data/rytecUK_SkyLive.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.wanwizard.eu/rytecUK_SkyLive.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://91.121.106.172/~rytecepg/epg_data/rytecUK_SkyLive.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://www.vuplus-community.net/rytec/rytecUK_SkyLive.xz'))
					f.write('{}</group>\r\n'.format(2 * indent))
					# UK - Sky Dead (xz)
					f.write('{}<group id="{}">\r\n'.format(2 * indent, 'UK - Sky Dead (xz)'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.xmltvepg.nl/rytecUK_SkyDead.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://rytecepg.ipservers.eu/epg_data/rytecUK_SkyDead.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.wanwizard.eu/rytecUK_SkyDead.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://91.121.106.172/~rytecepg/epg_data/rytecUK_SkyDead.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://www.vuplus-community.net/rytec/rytecUK_SkyDead.xz'))
					f.write('{}</group>\r\n'.format(2 * indent))
					# UK - Sports/Movies (xz)
					f.write('{}<group id="{}">\r\n'.format(2 * indent, 'UK - Sports/Movies (xz)'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://www.xmltvepg.nl/rytecUK_SportMovies.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://rytecepg.ipservers.eu/epg_data/rytecUK_SportMovies.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent, 'http://rytecepg.wanwizard.eu/rytecUK_SportMovies.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://91.121.106.172/~rytecepg/epg_data/rytecUK_SportMovies.xz'))
					f.write('{}<url>{}</url>\r\n'.format(3 * indent,
														'http://www.vuplus-community.net/rytec/rytecUK_SportMovies.xz'))
					f.write('{}</group>\r\n'.format(2 * indent))
					f.write('{}-->\r\n'.format(2 * indent))

				else:
					for group in self._xmltv_sources_list:
						f.write('{}<group id="{}">\r\n'.format(2 * indent, xml_escape(group)))
						for source in self._xmltv_sources_list[group]:
							f.write('{}<url>{}</url>\r\n'.format(3 * indent, xml_escape(source)))
						f.write('{}</group>\r\n'.format(2 * indent))
				f.write('{}</xmltvextrasources>\r\n'.format(indent))

				f.write('{}<categories>\r\n'.format(indent))
				for cat in self._category_order:
					if cat in self._dictchannels:
						if self._category_options[cat].get('type', 'live') == 'live':
							cat_title_override = self._category_options[cat].get('nameOverride', '')
							f.write('{}<category name="{}" nameOverride="{}" enabled="{}" customCategory="{}"/>\r\n'
									.format(2 * indent,
											xml_escape(cat),
											xml_escape(cat_title_override),
											str(self._category_options[cat].get('enabled', True)).lower(),
											str(self._category_options[cat].get('customCategory', False)).lower()
											))
						elif not vod_category_output:
							# Replace multivod categories with single VOD placeholder
							cat_title_override = ''
							cat_enabled = True
							if 'VOD' in self._category_options:
								cat_title_override = self._category_options['VOD'].get('nameOverride', '')
								cat_enabled = self._category_options['VOD'].get('enabled', True)
							f.write('{}<category name="{}" nameOverride="{}" enabled="{}" />\r\n'
									.format(2 * indent,
											'VOD',
											xml_escape(cat_title_override),
											str(cat_enabled).lower()
											))
							vod_category_output = True
						if self._category_options[cat].get('type', 'live') == 'vod' and self._category_options[cat].get('override'):
							# only the VOD categories of the override file, there can be hundreds
							f.write('{}<category name="{}" nameOverride="" enabled="{}" />\r\n'
									.format(2 * indent, xml_escape(cat), str(self._category_options[cat].get('enabled', True)).lower()))

				f.write('{}</categories>\r\n'.format(indent))

				f.write('{}<channels>\r\n'.format(indent))
				for cat in self._category_order:
					if cat in self._dictchannels:
						# Don't output any of the VOD channels
						if self._category_options[cat].get('type', 'live') == 'live':
							f.write('{}<!-- {} -->\r\n'.format(2 * indent, xml_safe_comment(xml_escape(cat))))
							for x in self._dictchannels[cat]:
								if not x['stream-name'].startswith('placeholder_'):
									f.write('{}<channel name="{}" nameOverride="{}" tvg-id="{}" enabled="{}" category="{}" categoryOverride="{}" serviceRef="{}" clearStreamUrl="{}" />\r\n'
											.format(2 * indent,
													xml_escape(x['stream-name']),
													xml_escape(x.get('nameOverride', '')),
													xml_escape(x['tvg-id']),
													str(x['enabled']).lower(),
													xml_escape(x['group-title']),
													xml_escape(x.get('categoryOverride', '')),
													xml_escape(x['serviceRef']),
													'false' if x['stream-url'] else 'true'
													))
								else:
									f.write(
										'{}<channel name="{}" category="{}" />\r\n'
										.format(2 * indent,
												'placeholder',
												xml_escape(cat),
												))

				f.write('{}</channels>\r\n'.format(indent))
				f.write('</mapping>')

	def _create_folder_bouquet(self, iptv_bouquets):
		"""Create a bouquet that contains the other bouquets of the provider"""
		provider_filename = self._get_safe_provider_filename()
		with self._open_bouquet(os.path.join(ENIGMAPATH, 'userbouquet.suls_iptv_{}_.tv'.format(provider_filename))) as f:
			f.write('#NAME {}\n'.format(self.config.name))
			f.writelines(iptv_bouquets)
		return [self._get_bouquet_index_name('', provider_filename)]

	def _create_new_channels_bouquet(self):
		"""Create a bouquet with the live channels the provider has added in the last days"""
		provider_filename = self._get_safe_provider_filename()
		known_file = os.path.join(CFGPATH, '{}-known-channels.json'.format(provider_filename))
		known = read_json(known_file)

		now = int(time.time())
		channels = {}  # name: first and last time the channel was in the playlist
		new = []
		for cat in self._category_order:
			options = self._category_options[cat]
			if options.get('type', 'live') != 'live':
				continue
			for x in self._dictchannels.get(cat, []):
				if x['stream-name'].startswith('placeholder_'):
					continue
				key = '{}\n{}'.format(x['group-title'], x['stream-name'])
				# nothing is new if the bouquet is created for the first time
				first = known.get(key, [now])[0] if known is not None else 0
				channels[key] = [first, now]
				if first > now - NEW_CHANNEL_DAYS * 86400 and x['enabled'] and options.get('enabled', True):
					new.append(x)
		for key, times in (known or {}).items():
			if key not in channels and times[1] > now - KNOWN_CHANNEL_DAYS * 86400:
				channels[key] = times
		write_file(known_file, json.dumps(channels, ensure_ascii=False))

		if not new:
			return []
		with self._open_bouquet(os.path.join(ENIGMAPATH, 'userbouquet.suls_iptv_{}_-new-.tv'.format(provider_filename))) as f:
			f.write('#NAME {} - New channels\n'.format(self.config.name))
			for x in new:
				self._save_bouquet_entry(f, x)
		return [self._get_bouquet_index_name('-new-', provider_filename)]

	def create_bouquets(self):
		"""Create the Enigma2 bouquets
		"""
		self._update_status('----Creating bouquets----')
		print('\n{}'.format(Status.message))
		self._bouquet_files = set()
		iptv_bouquet_list = []

		if self.config.all_bouquet:
			iptv_bouquet_list = self._create_all_channels_bouquet()

		vod_categories = list(cat for cat in self._category_order if self._category_options[cat].get('type', 'live') == 'vod')
		vod_category_output = False
		vod_bouquet_entry_output = False
		channel_number_start_offset_output = False

		cat_num = 0
		cat_filenames = set()
		for cat in self._category_order:
			if self._category_options[cat].get('type', 'live') == 'live':
				cat_enabled = self._category_options.get(cat, {}).get('enabled', True)
			else:
				cat_enabled = self._category_options.get('VOD', {}).get('enabled', True) and self._category_options[cat].get('enabled', True)

			if cat in self._dictchannels and cat_enabled:
				cat_title = get_category_title(cat, self._category_options)
				# create file
				# keep "Sport" and "Sport+" apart, provider names stay as they are (override file names depend on them)
				cat_filename = get_safe_filename(cat_title.replace('&', 'and').replace('+', '_plus'), 'cat{}'.format(cat_num))
				if cat_filename in cat_filenames:  # names that only differ in letters a file name can't have
					cat_filename = '{}_{}'.format(cat_filename, cat_num)
				cat_filenames.add(cat_filename)
				provider_filename = self._get_safe_provider_filename()

				if cat in vod_categories and not self.config.multi_vod:
					cat_filename = "VOD"

				bouquet_filepath = os.path.join(ENIGMAPATH, 'userbouquet.suls_iptv_{}_{}.tv'
												.format(provider_filename, cat_filename))
				if DEBUG:
					print("Creating: {}".format(bouquet_filepath))

				if cat not in vod_categories or self.config.multi_vod:
					with self._open_bouquet(bouquet_filepath) as f:
						bouquet_name = '{} - {}'.format(self.config.name, cat_title)
						if self._category_options[cat].get('type', 'live') == 'live':
							if cat in self._category_options and self._category_options[cat].get('nameOverride', False):
								bouquet_name = self._category_options[cat]['nameOverride']
						else:
							if 'VOD' in self._category_options and self._category_options['VOD'].get('nameOverride', False):
								bouquet_name = '{} - {}'\
									.format(self._category_options['VOD']['nameOverride'],
											cat_title.replace('VOD - ', ''))
						channel_num = 0
						f.write("#NAME {}\n".format(bouquet_name))
						if not channel_number_start_offset_output and not self.config.all_bouquet:
							# write place holder services (for channel numbering)
							for i in range(100):
								f.write('{}\n'.format(PLACEHOLDER_SERVICE))
							channel_number_start_offset_output = True
							channel_num += 1

						for x in self._dictchannels[cat]:
							if x.get('enabled') or x['stream-name'].startswith('placeholder_'):
								self._save_bouquet_entry(f, x)
							channel_num += 1

						while (channel_num % 100) != 0:
							f.write('{}\n'.format(PLACEHOLDER_SERVICE))
							channel_num += 1
				elif not vod_category_output and not self.config.multi_vod:
					# not multivod - output all the vod services in one file
					with self._open_bouquet(bouquet_filepath) as f:
						bouquet_name = '{} - VOD'.format(self.config.name)
						if 'VOD' in self._category_options and self._category_options['VOD'].get('nameOverride', False):
							bouquet_name = self._category_options['VOD']['nameOverride']

						channel_num = 0
						f.write("#NAME {}\n".format(bouquet_name))
						if not channel_number_start_offset_output and not self.config.all_bouquet:
							# write place holder services (for channel numbering)
							for i in range(100):
								f.write('{}\n'.format(PLACEHOLDER_SERVICE))
							channel_number_start_offset_output = True
							channel_num += 1

						for vodcat in vod_categories:
							if vodcat in self._dictchannels and self._category_options[vodcat].get('enabled', True):
								# Insert group description placeholder in bouquet
								f.write("#SERVICE 1:64:0:0:0:0:0:0:0:0:\n")
								f.write("#DESCRIPTION {}\n". format(vodcat))
								for x in self._dictchannels[vodcat]:
									self._save_bouquet_entry(f, x)
									channel_num += 1

								while (channel_num % 100) != 0:
									f.write('{}\n'.format(PLACEHOLDER_SERVICE))
									channel_num += 1
						vod_category_output = True

				# Add to bouquet index list
				if cat not in vod_categories or (cat in vod_categories and not vod_bouquet_entry_output):
					iptv_bouquet_list.append(self._get_bouquet_index_name(cat_filename, provider_filename))
					if cat in vod_categories and not self.config.multi_vod:
						vod_bouquet_entry_output = True
			cat_num += 1

		if self.config.new_bouquet:
			iptv_bouquet_list.extend(self._create_new_channels_bouquet())
		if self.config.bouquet_folder and iptv_bouquet_list:
			iptv_bouquet_list = self._create_folder_bouquet(iptv_bouquet_list)

		# write the bouquets.tv indexes
		self._save_bouquet_index_entries(iptv_bouquet_list)
		if iptv_bouquet_list:
			self._remove_old_bouquets()

		self._update_status('bouquets created ...')
		print(Status.message)

	def create_epgimporter_config(self):
		indent = "  "
		if DEBUG:
			print('creating EPGImporter config')
		# create channels file
		try:
			os.makedirs(EPGIMPORTPATH)
		except OSError as e:  # race condition guard
			if e.errno != errno.EEXIST:
				raise
		channels_filename = os.path.join(EPGIMPORTPATH, 'suls_iptv_{}_channels.xml'.format(self._get_safe_provider_filename()))

		if self._dictchannels:
			with open(channels_filename, "w+", encoding='utf-8') as f:
				f.write('<channels>\n')
				for cat in self._category_order:
					if cat in self._dictchannels and self._category_options.get(cat, {}).get('enabled', True):
						if self._category_options[cat].get('type', 'live') == 'live':
							cat_title = get_category_title(cat, self._category_options)

							f.write('{}<!-- {} -->\n'.format(indent, xml_safe_comment(xml_escape(cat_title))))
							for x in self._dictchannels[cat]:
								if not x['stream-name'].startswith('placeholder_'):
									tvg_id = x['tvg-id'] or x.get('nameOverride') or x['stream-name']
									if x['enabled'] and not x.get('dvb-epg'):  # satellite channels have their own EPG
										# force the epg channels to stream type '1'
										epg_service_ref = x['serviceRef']
										pos = epg_service_ref.find(':')
										if pos != -1:
											epg_service_ref = '1{}'.format(epg_service_ref[pos:])
										f.write('{}<channel id="{}">{}:http%3a//example.m3u8</channel> <!-- {} -->\n'
												.format(indent, xml_escape(tvg_id), epg_service_ref,
														xml_safe_comment(xml_escape(get_service_title(x)))))
				f.write('</channels>\n')

			# create epg-importer sources file for providers feed
			self._create_epgimport_source([[url] for url in self._get_epg_feeds()])

			# create epg-importer sources file for additional feeds
			for group in self._xmltv_sources_list:
				self._create_epgimport_source([self._xmltv_sources_list[group]], group)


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
			start = 'userbouquet.suls_iptv_{}_'.format(provider_name)
			files = []
			for line in index:
				if is_provider_bouquet(line, provider_name, names):
					fname = line.split('"')[1]
					if fname == start + '.tv':
						with open(os.path.join(ENIGMAPATH, fname), encoding='utf-8') as f:
							files.extend(x.split('"')[1] for x in f if 'FROM BOUQUET' in x)
					else:
						files.append(fname)
			for fname in files:
				if fname[len(start):].startswith(('VOD', 'vod_-_')) or not os.path.isfile(os.path.join(ENIGMAPATH, fname)):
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
		write_file(path, '#NAME {}\n{}'.format(name or 'IPTV favourites', ''.join(entries)))
		if not any(FAVOURITES_BOUQUET in line for line in index):
			if index and not index[-1].endswith('\n'):
				index[-1] += '\n'
			write_bouquet_index(index + ['#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "{}" ORDER BY bouquet\n'.format(FAVOURITES_BOUQUET)])
	else:
		write_bouquet_index([line for line in index if FAVOURITES_BOUQUET not in line])
		if os.path.isfile(path):
			os.remove(path)
	return len(entries)


class Config:
	def __init__(self):
		self.providers = OrderedDict()

	def make_default_config(self, configfile):
		print('Default configuration file created in {}\n'.format(os.path.join(CFGPATH, 'config.xml')))

		f = open(configfile, 'w', encoding='utf-8')
		f.write("""<!--\r
	E2m3u2bouquet supplier config file\r
	Add as many suppliers as required and run the script with no parameters\r
	this config file will be used and the relevant bouquets set up for all suppliers entered\r
	0 = No/false\r
	1 = Yes/true\r
	For elements with <![CDATA[]] enter value between brackets e.g. <![CDATA[mypassword]]>\r
-->\r
<config>\r
	<supplier>\r
		<name>Supplier Name 1</name><!-- Supplier Name -->\r
		<enabled>1</enabled><!-- Enable or disable the supplier (0 or 1) -->\r
		<m3uurl><![CDATA[http://address.yourprovider.com:80/get.php?username=USERNAME&password=PASSWORD&type=m3u_plus&output=ts]]></m3uurl><!-- Extended M3U url -->\r
		<epgurl><![CDATA[http://address.yourprovider.com:80/xmltv.php?username=USERNAME&password=PASSWORD]]></epgurl><!-- XMLTV EPG url -->\r
		<username><![CDATA[]]></username><!-- (Optional) will replace USERNAME placeholder in urls -->\r
		<password><![CDATA[]]></password><!-- (Optional) will replace PASSWORD placeholder in urls -->\r
		<iptvtypes>0</iptvtypes><!-- Change all streams to IPTV type (0 or 1) -->\r
		<streamtypetv></streamtypetv><!-- (Optional) Custom TV stream type (e.g. 1, 4097, 5001 or 5002) -->\r
		<streamtypevod></streamtypevod><!-- (Optional) Custom VOD stream type (e.g. 4097, 5001 or 5002) -->\r
		<multivod>0</multivod><!-- Split VOD into seperate categories (0 or 1) -->\r
		<allbouquet>1</allbouquet><!-- Create all channels bouquet -->\r
		<picons>0</picons><!-- Automatically download Picons (0 or 1) -->\r
		<iconpath>/usr/share/enigma2/picon/</iconpath><!-- Location to store picons -->\r
		<xcludesref>1</xcludesref><!-- Disable service ref overriding from override.xml file (0 or 1) -->\r
		<bouqueturl><![CDATA[]]></bouqueturl><!-- (Optional) url to download providers bouquet - to map custom service references -->\r
		<bouquetdownload>0</bouquetdownload><!-- Download providers bouquet (use default url) must have username and password set above - to map custom service references -->\r
		<bouquettop>0</bouquettop><!-- Place IPTV bouquets at top (0 or 1)-->\r
	</supplier>\r
	<supplier>\r
		<name>Supplier Name</name><!-- Supplier Name -->\r
		<enabled>0</enabled><!-- Enable or disable the supplier (0 or 1) -->\r
		<m3uurl><![CDATA[http://address.yourprovider.com:80/get.php?username=USERNAME&password=PASSWORD&type=m3u_plus&output=ts]]></m3uurl><!-- Extended M3U url -->\r
		<epgurl><![CDATA[http://address.yourprovider.com:80/xmltv.php?username=USERNAME&password=PASSWORD]]></epgurl><!-- XMLTV EPG url -->\r
		<username><![CDATA[]]></username><!-- (Optional) will replace USERNAME placeholder in urls -->\r
		<password><![CDATA[]]></password><!-- (Optional) will replace PASSWORD placeholder in urls -->\r
		<iptvtypes>0</iptvtypes><!-- Change all streams to IPTV type (0 or 1) -->\r
		<streamtypetv></streamtypetv><!-- (Optional) Custom TV service type (e.g. 1, 4097, 5001 or 5002) -->\r
		<streamtypevod></streamtypevod><!-- (Optional) Custom VOD service type (e.g. 4097, 5001 or 5002) -->\r
		<multivod>0</multivod><!-- Split VOD into seperate categories (0 or 1) -->\r
		<allbouquet>1</allbouquet><!-- Create all channels bouquet -->\r
		<picons>0</picons><!-- Automatically download Picons (0 or 1) -->\r
		<iconpath>/usr/share/enigma2/picon/</iconpath><!-- Location to store picons -->\r
		<xcludesref>1</xcludesref><!-- Disable service ref overriding from override.xml file (0 or 1) -->\r
		<bouqueturl><![CDATA[]]></bouqueturl><!-- (Optional) url to download providers bouquet - to map custom service references -->\r
		<bouquetdownload>0</bouquetdownload><!-- Download providers bouquet (use default url) must have username and password set above - to map custom service references -->\r
		<bouquettop>0</bouquettop><!-- Place IPTV bouquets at top (0 or 1)--> \r
	</supplier>\r
</config>""")

	def read_config(self, configfile):
		""" Read Config from file """
		self.providers = OrderedDict()

		try:
			tree = ET.ElementTree(file=configfile)
			provider_num = 0
			for node in tree.findall('.//supplier'):
				provider = ProviderConfig()

				if node is not None:
					for child in node:
						if child.tag == 'name':
							provider.name = '' if child.text is None else child.text.strip()
						if child.tag == 'enabled':
							provider.enabled = True if child.text == '1' else False
						if child.tag == 'settingslevel':
							provider.settings_level = '' if child.text is None else child.text.strip()
						if child.tag == 'm3uurl':
							provider.m3u_url = '' if child.text is None else child.text.strip()
						if child.tag == 'epgurl':
							provider.epg_url = '' if child.text is None else child.text.strip()
						if child.tag == 'username':
							provider.username = '' if child.text is None else child.text.strip()
						if child.tag == 'password':
							provider.password = '' if child.text is None else child.text.strip()
						if child.tag == 'providerupdate':
							provider.provider_update_url = '' if child.text is None else child.text.strip()
						if child.tag == 'providerhideurls':
							provider.provider_hide_urls = True if child.text == '1' else False
						if child.tag == 'iptvtypes':
							provider.iptv_types = True if child.text == '1' else False
						if child.tag == 'streamtypetv':
							provider.streamtype_tv = '' if child.text is None else child.text.strip()
						if child.tag == 'streamtypevod':
							provider.streamtype_vod = '' if child.text is None else child.text.strip()
						if child.tag == 'multivod':
							provider.multi_vod = True if child.text == '1' else False
						if child.tag == 'allbouquet':
							provider.all_bouquet = True if child.text == '1' else False
						if child.tag == 'picons':
							provider.picons = True if child.text == '1' else False
						if child.tag == 'iconpath':
							provider.icon_path = '' if child.text is None else child.text.strip()
						if child.tag == 'xcludesref':
							provider.sref_override = True if child.text == '0' else False
						if child.tag == 'bouqueturl':
							provider.bouquet_url = '' if child.text is None else child.text.strip()
						if child.tag == 'bouquetdownload':
							provider.bouquet_download = True if child.text == '1' else False
						if child.tag == 'bouquettop':
							provider.bouquet_top = True if child.text == '1' else False
						if child.tag == 'epgoffset':
							provider.epg_offset = to_int(child.text)
						if child.tag == 'xtreamapi':
							provider.xtream_api = child.text == '1'
						if child.tag == 'bouquetfolder':
							provider.bouquet_folder = child.text == '1'
						if child.tag == 'newbouquet':
							provider.new_bouquet = child.text == '1'
						if child.tag == 'removeduplicates':
							provider.remove_duplicates = child.text == '1'
						if child.tag == 'qualityfilter':
							provider.quality_filter = '' if child.text is None else child.text.strip()
						if child.tag == 'excluderegex':
							provider.exclude_regex = '' if child.text is None else child.text.strip()
						if child.tag == 'dvbepg':
							provider.dvb_epg = child.text == '1'
						if child.tag == 'epgmatch':
							provider.epg_match = child.text == '1'
						if child.tag == 'epgcountries':
							provider.epg_countries = '' if child.text is None else child.text.strip()
						if child.tag == 'cleannames':
							provider.clean_names = '' if child.text is None else child.text.strip()
						if child.tag == 'namerules':
							provider.name_rules = '' if child.text is None else child.text.strip()
						if child.tag == 'lastproviderupdate':
							provider.last_provider_update = 0 if child.text is None else child.text.strip()
						provider.num = provider_num

				if provider.name:
					self.providers[provider.name] = provider
					provider_num += 1
		except Exception:
			msg = 'Corrupt config.xml file'
			print(msg)
			if DEBUG:
				raise Exception(msg)

	def write_config(self):
		"""Write providers to config file
		Manually write instead of using ElementTree so that we can format the file for easy human editing
		(inc. Windows line endings)
		"""

		config_file = os.path.join(os.path.join(CFGPATH, 'config.xml'))
		indent = "  "

		if self.providers:
			with open(config_file + '.new', 'w', encoding='utf-8', newline='') as f:
				f.write('<!--\r\n')
				f.write('{}E2m3u2bouquet supplier config file\r\n'.format(indent))
				f.write('{}Add as many suppliers as required\r\n'.format(indent))
				f.write('{}this config file will be used and the relevant bouquets set up for all suppliers entered\r\n'.format(indent))
				f.write('{}0 = No/False\r\n'.format(indent))
				f.write('{}1 = Yes/True\r\n'.format(indent))
				f.write('{}For elements with <![CDATA[]] enter value between empty brackets e.g. <![CDATA[mypassword]]>\r\n'.format(indent))
				f.write('-->\r\n')
				f.write('<config>\r\n')

				for key, provider in self.providers.items():
					f.write('{}<supplier>\r\n'.format(indent))
					f.write('{}<name>{}</name><!-- Supplier Name -->\r\n'.format(2 * indent, xml_escape(provider.name)))
					f.write('{}<enabled>{}</enabled><!-- Enable or disable the supplier (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.enabled else '0'))
					f.write('{}<settingslevel>{}</settingslevel>\r\n'.format(2 * indent, provider.settings_level))
					f.write('{}<m3uurl><![CDATA[{}]]></m3uurl><!-- Extended M3U url --> \r\n'.format(2 * indent, provider.m3u_url))
					f.write('{}<epgurl><![CDATA[{}]]></epgurl><!-- XMLTV EPG url -->\r\n'.format(2 * indent, provider.epg_url))
					f.write('{}<username><![CDATA[{}]]></username><!-- (Optional) will replace USERNAME placeholder in urls -->\r\n'.format(2 * indent, provider.username))
					f.write('{}<password><![CDATA[{}]]></password><!-- (Optional) will replace PASSWORD placeholder in urls -->\r\n'.format(2 * indent, provider.password))
					f.write('{}<providerupdate><![CDATA[{}]]></providerupdate><!-- (Optional) Provider update url -->\r\n'.format(2 * indent, provider.provider_update_url))
					f.write('{}<providerhideurls>{}</providerhideurls><!-- (Optional) Hide Provider urls in plugin -->\r\n'.format(2 * indent, '1' if provider.provider_hide_urls else '0'))
					f.write('{}<iptvtypes>{}</iptvtypes><!-- Change all TV streams to IPTV type (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.iptv_types else '0'))
					f.write('{}<streamtypetv>{}</streamtypetv><!-- (Optional) Custom TV stream type (e.g. 1, 4097, 5001 or 5002 -->\r\n'.format(2 * indent, provider.streamtype_tv))
					f.write('{}<streamtypevod>{}</streamtypevod><!-- (Optional) Custom VOD stream type (e.g. 4097, 5001 or 5002 -->\r\n'.format(2 * indent, provider.streamtype_vod))
					f.write('{}<multivod>{}</multivod><!-- Split VOD into seperate categories (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.multi_vod else '0'))
					f.write('{}<allbouquet>{}</allbouquet><!-- Create all channels bouquet (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.all_bouquet else '0'))
					f.write('{}<picons>{}</picons><!-- Automatically download Picons (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.picons else '0'))
					f.write('{}<iconpath>{}</iconpath><!-- Location to store picons) -->\r\n'.format(2 * indent, provider.icon_path if provider.icon_path else ''))
					f.write('{}<xcludesref>{}</xcludesref><!-- Disable service ref overriding from override.xml file (0 or 1) -->\r\n'.format(2 * indent, '0' if provider.sref_override else '1'))
					f.write('{}<bouqueturl><![CDATA[{}]]></bouqueturl><!-- (Optional) url to download providers bouquet - to map custom service references -->\r\n'.format(2 * indent, provider.bouquet_url))
					f.write('{}<bouquetdownload>{}</bouquetdownload><!-- Download providers bouquet (uses default url) must have username and password set above - to map custom service references -->\r\n'.format(2 * indent, '1' if provider.bouquet_download else '0'))
					f.write('{}<bouquettop>{}</bouquettop><!-- Place IPTV bouquets at top (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.bouquet_top else '0'))
					f.write('{}<epgoffset>{}</epgoffset><!-- Hours to add to the times of the EPG (e.g. -1 or 2) -->\r\n'.format(2 * indent, provider.epg_offset))
					f.write('{}<xtreamapi>{}</xtreamapi><!-- Read the channels from the Xtream API instead of the m3u file (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.xtream_api else '0'))
					f.write('{}<bouquetfolder>{}</bouquetfolder><!-- Put all bouquets of the supplier into one bouquet (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.bouquet_folder else '0'))
					f.write('{}<newbouquet>{}</newbouquet><!-- Create a bouquet with the new channels (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.new_bouquet else '0'))
					f.write('{}<removeduplicates>{}</removeduplicates><!-- Remove channels with the same name in a bouquet (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.remove_duplicates else '0'))
					f.write('{}<qualityfilter><![CDATA[{}]]></qualityfilter><!-- no_sd = no SD channel if the bouquet has it in HD, no_uhd = no UHD channels -->\r\n'.format(2 * indent, provider.quality_filter))
					f.write('{}<excluderegex><![CDATA[{}]]></excluderegex><!-- (Optional) Remove live channels whose name matches this regular expression -->\r\n'.format(2 * indent, provider.exclude_regex))
					f.write('{}<dvbepg>{}</dvbepg><!-- Use the EPG and picon of the satellite channel with the same name (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.dvb_epg else '0'))
					f.write('{}<epgmatch>{}</epgmatch><!-- Find the EPG of channels without a valid tvg-id by name (0 or 1) -->\r\n'.format(2 * indent, '1' if provider.epg_match else '0'))
					f.write('{}<epgcountries><![CDATA[{}]]></epgcountries><!-- (Optional) Countries of the own satellite channels and the EPG, e.g. DE, AT -->\r\n'.format(2 * indent, provider.epg_countries))
					f.write('{}<cleannames>{}</cleannames><!-- Remove from the names of the channels: country, quality or all -->\r\n'.format(2 * indent, provider.clean_names))
					f.write('{}<namerules><![CDATA[{}]]></namerules><!-- (Optional) Replace text in the names: regular expression=>new text;;regular expression=>new text -->\r\n'.format(2 * indent, provider.name_rules))
					f.write('{}<lastproviderupdate>{}</lastproviderupdate><!-- Internal use -->\r\n'.format(2 * indent, provider.last_provider_update))
					f.write('{}</supplier>\r\n'.format(indent))
				f.write('</config>\r\n')
				f.flush()
				os.fsync(f.fileno())
			os.replace(config_file + '.new', config_file)
		else:
			# no providers delete config file
			if os.path.isfile(os.path.join(CFGPATH, 'config.xml')):
				print('no providers remove config')
				os.remove(os.path.join(CFGPATH, 'config.xml'))


def get_parser_args(program_license, program_version_message):
	# this function is only used by main() when testing from the command line
	parser = ArgumentParser(description=program_license, formatter_class=RawDescriptionHelpFormatter)
	# URL Based Setup
	urlgroup = parser.add_argument_group('URL Based Setup')
	urlgroup.add_argument('-m', '--m3uurl', dest='m3uurl', action='store',
						help='URL to download m3u data from (required)')
	urlgroup.add_argument('-e', '--epgurl', dest='epgurl', action='store',
						help='URL source for XML TV epg data sources')
	# Provider based setup
	providergroup = parser.add_argument_group('Provider Based Setup')
	providergroup.add_argument('-n', '--providername', dest='providername', action='store',
							help='Host IPTV provider name (e.g. FAB/EPIC) (required)')
	providergroup.add_argument('-u', '--username', dest='username', action='store',
							help='Your IPTV username (required)')
	providergroup.add_argument('-p', '--password', dest='password', action='store',
							help='Your IPTV password (required)')
	# Options
	parser.add_argument('-i', '--iptvtypes', dest='iptvtypes', action='store_true',
						help='Treat all stream references as IPTV stream type. (required for some enigma boxes)')
	parser.add_argument('-sttv', '--streamtype_tv', dest='sttv', action='store', type=int,
						help='Stream type for TV (e.g. 1, 4097, 5001 or 5002) overrides iptvtypes')
	parser.add_argument('-stvod', '--streamtype_vod', dest='stvod', action='store', type=int,
						help='Stream type for VOD (e.g. 4097, 5001 or 5002) overrides iptvtypes')
	parser.add_argument('-M', '--multivod', dest='multivod', action='store_true',
						help='Create multiple VOD bouquets rather single VOD bouquet')
	parser.add_argument('-a', '--allbouquet', dest='allbouquet', action='store_true',
						help='Create all channels bouquet')
	parser.add_argument('-P', '--picons', dest='picons', action='store_true',
						help='Automatically download of Picons, this option will slow the execution')
	parser.add_argument('-q', '--iconpath', dest='iconpath', action='store',
						help='Option path to store picons, if not supplied defaults to /usr/share/enigma2/picon/')
	parser.add_argument('-xs', '--xcludesref', dest='xcludesref', action='store_true',
						help='Disable service ref overriding from override.xml file')
	parser.add_argument('-b', '--bouqueturl', dest='bouqueturl', action='store',
						help='URL to download providers bouquet - to map custom service references')
	parser.add_argument('-bd', '--bouquetdownload', dest='bouquetdownload', action='store_true',
						help='Download providers bouquet (use default url) - to map custom service references')
	parser.add_argument('-bt', '--bouquettop', dest='bouquettop', action='store_true',
						help='Place IPTV bouquets at top')
	parser.add_argument('-U', '--uninstall', dest='uninstall', action='store_true',
						help='Uninstall all changes made by this script')
	parser.add_argument('-V', '--version', action='version', version=program_version_message)
	return parser


def main(argv=None):  # IGNORE:C0111
	# for testing from the command line, e.g. "python /usr/lib/enigma2/python/Plugins/Extensions/E2m3u2bouquet/e2m3u2bouquet.py"
	if argv is None:
		argv = sys.argv
	else:
		sys.argv.extend(argv)
	program_name = os.path.basename(sys.argv[0])
	program_version = "v%s" % __version__
	program_build_date = str(__updated__)
	program_version_message = '%(prog)s {} ({})'.format(program_version, program_build_date)
	program_shortdesc = __doc__.split("\n")[1]
	program_license = """{}

  Copyright 2017. All rights reserved.
  Created on {}.
  Licensed under GNU GENERAL PUBLIC LICENSE version 3
  Distributed on an "AS IS" basis without warranties
  or conditions of any kind, either express or implied.

USAGE
""".format(program_shortdesc, str(__date__))

	try:
		# Setup argument parser
		parser = get_parser_args(program_license, program_version_message)
		args = parser.parse_args()
		uninstall = args.uninstall

		# Core program logic starts here
		socket.setdefaulttimeout(30)
		display_welcome()

		if uninstall:
			# Clean up any existing files
			uninstaller()
			# reload bouquets
			reload_bouquets()
			print("Uninstall only, program exiting ...")
			sys.exit(1)  # Quit here if we just want to uninstall
		else:
			make_config_folder()

		# create provider from command line based setup (if passed)
		args_config = ProviderConfig()
		args_config.m3u_url = args.m3uurl
		args_config.epg_url = args.epgurl
		args_config.iptv_types = args.iptvtypes
		args_config.multi_vod = args.multivod
		args_config.all_bouquet = args.allbouquet
		args_config.bouquet_url = args.bouqueturl
		args_config.bouquet_download = args.bouquetdownload
		args_config.picons = args.picons
		args_config.icon_path = args.iconpath
		args_config.sref_override = not args.xcludesref
		args_config.bouquet_top = args.bouquettop
		args_config.name = args.providername
		args_config.username = args.username
		args_config.password = args.password
		args_config.streamtype_tv = args.sttv
		args_config.streamtype_vod = args.stvod

		if args_config.m3u_url:
			print('\n**************************************')
			print('E2m3u2bouquet - Command line based setup')
			print('**************************************\n')
			args_provider = Provider(args_config)
			args_provider.process_provider()
			reload_bouquets()
			display_end_msg()
		else:
			print('\n********************************')
			print('E2m3u2bouquet - Config based setup')
			print('********************************\n')
			e2m3u2b_config = Config()
			if os.path.isfile(os.path.join(CFGPATH, 'config.xml')):
				e2m3u2b_config.read_config(os.path.join(CFGPATH, 'config.xml'))
				providers_updated = False

				for key, provider_config in e2m3u2b_config.providers.items():
					if provider_config.enabled:
						if provider_config.name.startswith('Supplier Name'):
							print("Please enter your details in the config file in - {}".format(os.path.join(CFGPATH, 'config.xml')))
							sys.exit(2)
						else:
							print('\n********************************')
							print('Config based setup - {}'.format(provider_config.name))
							print('********************************\n')
							provider = Provider(provider_config)

							if int(time.time()) - int(provider.config.last_provider_update) > 21600:
								# wait at least 6 hours (21600s) between update checks
								providers_updated = provider.provider_update()
							provider.process_provider()
					else:
						print('\nProvider: {} is disabled - skipping.........\n'.format(provider_config.name))

				if providers_updated:
					e2m3u2b_config.write_config()

				reload_bouquets()
				display_end_msg()
			else:
				e2m3u2b_config.make_default_config(os.path.join(CFGPATH, 'config.xml'))
				print('Please ensure correct command line options are passed to the program \n'
					'or populate the config file in {} \n'
					'for help use --help\n'.format(os.path.join(CFGPATH, 'config.xml')))
				parser.print_usage()
				sys.exit(1)

	except KeyboardInterrupt:
		# handle keyboard interrupt
		return 0

	except Exception as e:
		if DEBUG:
			raise e
		indent = len(program_name) * " "
		sys.stderr.write(program_name + ": " + repr(e) + "\n")
		sys.stderr.write(indent + "  for help use --help")
		return 2


if __name__ == "__main__":
	if TESTRUN:
		EPGIMPORTPATH = "H:/Satelite Stuff/epgimport/"
		ENIGMAPATH = "H:/Satelite Stuff/enigma2/"
		PICONSPATH = "H:/Satelite Stuff/picons/"
		CFGPATH = os.path.join(ENIGMAPATH, 'e2m3u2bouquet/')
	sys.exit(main())
else:
	IMPORTED = True
