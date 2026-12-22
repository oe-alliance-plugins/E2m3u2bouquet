"""Assign the EPG of the channels by hand"""
import json
import os
import xml.etree.ElementTree as ET

from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.Label import Label
from Components.Sources.List import List
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Screens.VirtualKeyBoard import VirtualKeyBoard
from twisted.internet import threads

from . import _, e2m3u2bouquet, epgmatch, log
from .skinparts import get_list, get_skin, get_text


def load_channels(provider_name, provider):
	"""Read the channels of the last update and everything that can be assigned to them"""
	path = os.path.join(e2m3u2bouquet.CFGPATH, provider_name)
	countries = epgmatch.get_countries(provider.epg_countries)
	dvb_channels = epgmatch.read_dvb_channels(e2m3u2bouquet.ENIGMAPATH)
	epg_channels = e2m3u2bouquet.read_json(path + '-epg-channels.json', {}).get('channels', {})
	dvb_index = epgmatch.get_dvb_index(dvb_channels) if provider.dvb_epg else {}
	epg_index = epgmatch.XmltvIndex(epg_channels, countries) if provider.epg_match and epg_channels else None
	channels = []
	seen = set()
	for node in ET.parse(path + '-sort-current.xml').iter('channel'):
		name, group = node.get('name'), node.get('category', '')
		if name == 'placeholder' or name in seen:  # the same channel in several bouquets
			continue
		seen.add(name)
		found = epgmatch.find_dvb_channel(name, group, dvb_index, countries)
		epg_id = node.get('tvg-id', '')
		if epg_index and epg_id.lower() not in epg_index.ids:
			epg_id = epg_index.find(name, group) or ''
		channels.append({'name': name, 'group': group, 'title': node.get('nameOverride') or name, 'automatic': found[0] if found else epg_id})
	return {
		'channels': channels,
		'candidates': [(name, {'ref': reference, 'name': name}) for name, reference in dvb_channels]
		+ [(names[0] if names else epg_id, {'id': epg_id, 'name': epg_id}) for epg_id, names in epg_channels.items()],
		'assigned': e2m3u2bouquet.read_json(path + '-epg-map.json', {}),
	}


class E2m3u2b_Channels(Screen):
	skin = get_skin(4, get_list(440, get_text(10, 420, 0), get_text(440, 320, 1)) + '<widget name="status" position="10,510" size="780,40" font="Regular;20" halign="center" valign="center" />')
	closed = True  # enigma2 deletes all attributes of the object when the screen is closed

	def __init__(self, session, provider_config):
		Screen.__init__(self, session)
		self.setTitle(_('Assign the EPG - {}').format(provider_config.name))
		self.provider_config = provider_config
		self.provider_name = provider_config.get_file_name()
		self.data = None
		self.shown_channels = []
		self.only_missing = False
		self.search = ''
		self.changed = False
		self.closed = False

		self['list'] = List([])
		self['status'] = Label(_('Please wait...'))
		self['key_red'] = Button(_('Close'))
		self['key_green'] = Button(_('Assign'))
		self['key_yellow'] = Button(_('Without EPG'))
		self['key_blue'] = Button(_('Search'))
		self['actions'] = ActionMap(['OkCancelActions', 'ColorActions'], {'cancel': self.key_close, 'red': self.key_close}, -2)
		self['edit_actions'] = ActionMap(['OkCancelActions', 'ColorActions'],
			{
				'ok': self.key_ok,
				'green': self.key_ok,
				'yellow': self.key_missing,
				'blue': self.key_search,
			}, -2)
		self['edit_actions'].setEnabled(False)
		self.onFirstExecBegin.append(self.load)

	def load(self):
		d = threads.deferToThread(load_channels, self.provider_name, self.provider_config)
		d.addCallbacks(self.loaded, self.load_failed)

	def load_failed(self, failure):
		print('[e2m3u2b] unable to read the channels: ', failure.type.__name__, file=log)
		if not self.closed:
			self['status'].setText(_('No channels found. Please update this provider first.'))

	def loaded(self, data):
		if not self.closed:
			self.data = data
			self['edit_actions'].setEnabled(True)
			self.refresh()

	def get_epg(self, channel):
		"""Text for the EPG of a channel, empty if there is none"""
		choice = self.data['assigned'].get(channel['name'])
		if choice is None:
			return channel['automatic']
		return '* {}'.format(choice['name']) if choice.get('name') else ''

	def refresh(self, index=0):
		search = self.search.lower()
		self.shown_channels = [x for x in self.data['channels'] if (not search or search in x['title'].lower() or search in x['group'].lower())
			and not (self.only_missing and self.get_epg(x))]
		self['list'].setList([(x['title'], self.get_epg(x) or '-') for x in self.shown_channels])
		if self.shown_channels:
			self['list'].setIndex(min(index, len(self.shown_channels) - 1))
		self['key_yellow'].setText(_('All') if self.only_missing else _('Without EPG'))
		self['status'].setText(_('{} of {} channels, * = assigned by hand').format(len(self.shown_channels), len(self.data['channels'])))

	def key_missing(self):
		self.only_missing = not self.only_missing
		self.refresh()

	def key_search(self):
		self.session.openWithCallback(self.search_callback, VirtualKeyBoard, title=_('Search for a channel or bouquet'), text=self.search)

	def search_callback(self, text=None):
		if text is not None:
			self.search = text.strip()
			self.refresh()

	def key_ok(self):
		if self.shown_channels:
			self.channel = self.shown_channels[self['list'].getIndex()]
			self.show_candidates(self.channel['name'], self.data['candidates'])

	def show_candidates(self, name, candidates):
		choices = [(_('Automatic'), 'automatic'), (_('No satellite channel, EPG of the playlist'), 'none'), (_('Search'), 'search')]
		for text, choice in epgmatch.get_suggestions(name, self.channel['group'], candidates):
			choices.append(('{} ({})'.format(text, _('satellite') if choice.get('ref') else choice['id']), choice))
		self.session.openWithCallback(self.assign, ChoiceBox, title=self.channel['title'], list=choices)

	def candidate_search_callback(self, text=None):
		if text:
			self.show_candidates(text, [x for x in self.data['candidates'] if text.lower() in x[0].lower()])

	def assign(self, choice=None):
		if not choice:
			return
		choice = choice[1]
		if choice == 'search':
			self.session.openWithCallback(self.candidate_search_callback, VirtualKeyBoard, title=_('Search for a satellite channel or EPG'), text='')
			return
		assigned = dict(self.data['assigned'])
		if choice == 'automatic':
			assigned.pop(self.channel['name'], None)
		else:
			assigned[self.channel['name']] = {} if choice == 'none' else choice
		try:
			e2m3u2bouquet.write_file(os.path.join(e2m3u2bouquet.CFGPATH, self.provider_name + '-epg-map.json'), json.dumps(assigned, ensure_ascii=False, indent=1))
		except OSError as e:
			print('[e2m3u2b] unable to save the EPG: ', e, file=log)
			self.session.open(MessageBox, _('Unable to save the selection.'), MessageBox.TYPE_ERROR, timeout=10)
			return
		self.data['assigned'] = assigned
		self.changed = True
		self.refresh(self['list'].getIndex())

	def key_close(self):
		self.close(self.changed)
