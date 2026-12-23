import os
import tempfile

from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.config import config
from Components.Label import Label
from Components.ScrollLabel import ScrollLabel
from Components.Sources.List import List
from enigma import eEPGCache, eTimer
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Screens.Setup import Setup

from . import PluginLanguageDomain, _, e2m3u2bouquet, log
from . import plugin as E2m3u2b_Plugin
from .about import E2m3u2b_About
from .providers import E2m3u2b_Providers
from .skinparts import get_list, get_skin, get_text, load_blank

try:
	from Plugins.Extensions.EPGImport import EPGImport
except ImportError:
	EPGImport = None


class E2m3u2b_Menu(Screen):
	skin = get_skin(2, get_list(490, get_text(10, 750, 1)))

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_('IPTV Bouquet Maker'))
		self.skinName = ['E2m3u2b_Menu', 'AutoBouquetsMaker_Menu']

		self.entries = (
			(_('Configure'), self.open_config),
			(_('Providers'), lambda: self.session.open(E2m3u2b_Providers)),
			(_('Create Bouquets'), self.manual_update),
			(_('Status'), lambda: self.session.open(E2m3u2b_Status)),
			(_('Reset Bouquets'), self.reset_bouquets),
			(_('Show Log'), lambda: self.session.open(E2m3u2b_Log)),
			(_('About'), lambda: self.session.open(E2m3u2b_About)),
		)
		self['list'] = List([])
		self['key_red'] = Button(_('Exit'))
		self['key_green'] = Button(_('Run'))
		self['actions'] = ActionMap(['ColorActions', 'SetupActions', 'MenuActions'],
			{
				'red': self.close,
				'green': self.manual_update,
				'cancel': self.close,
				'ok': self.openSelected,
				'menu': self.close,
			}, -2)

		self.epgimport = None
		if EPGImport and config.plugins.e2m3u2b.do_epgimport.value:
			# skip channelfilter for IPTV
			self.epgimport = EPGImport.EPGImport(eEPGCache.getInstance(), lambda x: True)
		self.onLayoutFinish.append(self.layout_finished)

	def layout_finished(self):
		# enigma2 adapts a list to the resolution only if it is filled after the layout. Skins can show an icon first
		self['list'].setList([(load_blank(), text) for text, _function in self.entries])

	def openSelected(self):
		self.entries[self['list'].getIndex()][1]()

	def open_config(self):
		self.session.openWithCallback(E2m3u2b_Plugin.done_configuring, E2m3u2b_Config)

	def manual_update(self):
		self.session.open(E2m3u2b_Update, self.epgimport)

	def reset_bouquets(self):
		if e2m3u2bouquet.Status.is_running:
			self.session.open(MessageBox, _('Update still in progress. Please wait.'), MessageBox.TYPE_ERROR, timeout=10)
			return
		self.session.openWithCallback(self.reset_bouquets_callback, MessageBox,
			_('This will remove the IPTV Bouquets and Epg Importer configs that have been created.\nProceed?'), MessageBox.TYPE_YESNO, default=False)

	def reset_bouquets_callback(self, confirmed):
		if confirmed:
			try:
				e2m3u2bouquet.uninstaller()
			except OSError as e:
				print('[e2m3u2b] unable to remove the bouquets: ', e, file=log)
			e2m3u2bouquet.reload_bouquets()


class E2m3u2b_Config(Setup):
	def __init__(self, session):
		Setup.__init__(self, session, 'E2m3u2b_Config', 'Extensions/E2m3u2bouquet', PluginLanguageDomain)


class E2m3u2b_Status(Screen):
	skin = get_skin(1, '<widget name="about" position="10,60" size="780,490" font="Regular;20" />')

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_('Status'))
		self.skinName = ['E2m3u2b_Status', 'AutoBouquetsMaker_About']

		self['about'] = Label('{}\n\n{}'.format(_('Last channel update: {}').format(config.plugins.e2m3u2b.last_update.value or _('never')), e2m3u2bouquet.Status.message))
		self['key_red'] = Button(_('Close'))
		self['actions'] = ActionMap(['SetupActions', 'ColorActions', 'MenuActions'], {'red': self.close, 'cancel': self.close, 'menu': self.close}, -2)


class E2m3u2b_Log(Screen):
	skin = get_skin(2, '<widget name="list" position="10,60" size="780,490" font="Regular;18" />')

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_('Log'))
		self.skinName = ['E2m3u2b_Log', 'AutoBouquetsMaker_Log']

		self['key_red'] = Button(_('Close'))
		self['key_green'] = Button(_('Save'))
		self['list'] = ScrollLabel(log.getvalue())
		self['actions'] = ActionMap(['DirectionActions', 'OkCancelActions', 'ColorActions', 'MenuActions'],
			{
				'red': self.close,
				'green': self.keySave,
				'cancel': self.close,
				'ok': self.close,
				'left': self['list'].pageUp,
				'right': self['list'].pageDown,
				'up': self['list'].pageUp,
				'down': self['list'].pageDown,
				'pageUp': self['list'].pageUp,
				'pageDown': self['list'].pageDown,
				'menu': self.close,
			}, -2)

	def keySave(self):
		filename = os.path.join(tempfile.gettempdir(), 'e2m3u2bouquet.log')
		try:
			with open(filename, 'w', encoding='utf-8') as f:
				f.write(log.getvalue())
		except OSError as e:
			self.session.open(MessageBox, str(e), MessageBox.TYPE_ERROR, timeout=10)
			return
		self.session.open(MessageBox, _('Log file has been saved to the tmp directory'), MessageBox.TYPE_INFO, timeout=30)


class E2m3u2b_Update(Screen):
	skin = get_skin(1, '<widget name="about" position="10,60" size="780,490" font="Regular;20" />')

	def __init__(self, session, epgimport, provider_name=None, accept_short_playlist=False):
		Screen.__init__(self, session)
		self.setTitle(_('Create Bouquets'))
		self.skinName = ['E2m3u2b_Update', 'AutoBouquetsMaker_About']
		self.epgimport = epgimport
		self.provider_name = provider_name
		self.accept_short_playlist = accept_short_playlist

		self['about'] = Label(_('Starting...'))
		self['key_red'] = Button(_('Close'))
		self['actions'] = ActionMap(['SetupActions', 'ColorActions', 'MenuActions'], {'red': self.close, 'cancel': self.close, 'menu': self.close}, -2)
		self.status_timer = eTimer()
		self.status_timer.callback.append(self.update_status)
		self.onClose.append(self.stop_timer)
		self.onFirstExecBegin.append(self.manual_update)

	def stop_timer(self):
		self.status_timer.stop()
		self.status_timer.callback.remove(self.update_status)  # else the timer keeps the closed screen in the memory

	def manual_update(self):
		if e2m3u2bouquet.Status.is_running or self.epgimport and self.epgimport.isImportRunning():
			self.session.openWithCallback(lambda *_args: self.close(), MessageBox, _('Update still in progress. Please wait.'), MessageBox.TYPE_ERROR, timeout=10)
		else:
			self.session.openWithCallback(self.manual_update_callback, MessageBox, _('Update of channels will start. This may take a few minutes.\nProceed?'),
				MessageBox.TYPE_YESNO, timeout=15, default=True)

	def manual_update_callback(self, confirmed):
		if confirmed:
			E2m3u2b_Plugin.start_update(self.epgimport, self.provider_name, self.accept_short_playlist)
			self.update_status()
			self.status_timer.start(1000)
		else:
			self.close()

	def update_status(self):
		if self.epgimport and self.epgimport.isImportRunning():
			text = _('EPG Import: Importing {} {} events').format(self.epgimport.source.description, self.epgimport.eventCount)
		else:
			text = e2m3u2bouquet.Status.message
		self['about'].setText(text)
