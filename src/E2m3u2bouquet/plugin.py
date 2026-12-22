import os
import time
import traceback

from Components.config import ConfigClock, ConfigEnableDisable, ConfigSelection, ConfigSelectionNumber, ConfigSubsection, ConfigText, ConfigYesNo, config
from Components.PluginComponent import plugins
from enigma import eEPGCache, eTimer
from Plugins.Plugin import PluginDescriptor
from Screens.MessageBox import MessageBox
from Tools.Notifications import AddPopup
from twisted.internet import threads

from . import _, e2m3u2bouquet, log

try:
	from Plugins.Extensions.EPGImport import EPGConfig, EPGImport
except ImportError:
	EPGImport = None
	EPGConfig = None

config.plugins.e2m3u2b = ConfigSubsection()
config.plugins.e2m3u2b.debug = ConfigEnableDisable(default=False)
config.plugins.e2m3u2b.autobouquetupdate = ConfigYesNo(default=False)
config.plugins.e2m3u2b.scheduletype = ConfigSelection(default='interval', choices=[('interval', _('interval')), ('fixed time', _('fixed time'))])
config.plugins.e2m3u2b.updateinterval = ConfigSelectionNumber(default=6, min=2, max=48, stepwidth=1)
config.plugins.e2m3u2b.schedulefixedtime = ConfigClock(default=0)
config.plugins.e2m3u2b.autobouquetupdateatboot = ConfigYesNo(default=False)
config.plugins.e2m3u2b.last_update = ConfigText()
config.plugins.e2m3u2b.extensions = ConfigYesNo(default=False)
config.plugins.e2m3u2b.mainmenu = ConfigYesNo(default=False)
config.plugins.e2m3u2b.do_epgimport = ConfigYesNo(default=True)
config.plugins.e2m3u2b.expirywarning = ConfigSelection(default='7', choices=[('0', _('off')), ('3', '3'), ('7', '7'), ('14', '14'), ('30', '30')])
config.plugins.e2m3u2b.favkeywords = ConfigText(default='', fixed_size=False, visible_width=40)
config.plugins.e2m3u2b.favname = ConfigText(default=_('IPTV favourites'), fixed_size=False, visible_width=40)
config.plugins.e2m3u2b.archive = ConfigYesNo(default=False)

from .menu import E2m3u2b_Menu  # noqa: E402 - needs the config entries above

PLUGIN_NAME = 'IPTV Bouquet Maker'

autoStartTimer = None


class AutoStartTimer:
	def __init__(self):
		self.wake = 0
		self.timer = eTimer()
		self.timer.callback.append(self.on_timer)
		self.update()

	@staticmethod
	def get_wake_time():
		"""Return the time of the next update, None if there is none"""
		if not config.plugins.e2m3u2b.autobouquetupdate.value:
			return None
		now = int(time.time())
		if config.plugins.e2m3u2b.scheduletype.value == 'interval':
			return now + config.plugins.e2m3u2b.updateinterval.value * 3600
		hour, minute = config.plugins.e2m3u2b.schedulefixedtime.value
		today = time.localtime(now)
		# mktime also finds the right day and time at the end of a month and when the summer time starts or ends
		wake, tomorrow = (int(time.mktime((today.tm_year, today.tm_mon, today.tm_mday + days, hour, minute, 0, 0, 0, -1))) for days in (0, 1))
		return wake if wake > now else tomorrow

	def update(self):
		self.timer.stop()
		self.wake = self.get_wake_time()
		if self.wake:
			self.timer.startLongTimer(self.wake - int(time.time()))
			print('[e2m3u2b] next update: ', time.strftime('%Y-%m-%d %H:%M', time.localtime(self.wake)), file=log)

	def on_timer(self):
		# the clock can have been wrong when the timer was started
		if self.wake and time.time() > self.wake - 60:
			run_update()
		self.update()


def start_update(epgimport=None, provider_name=None, accept_short_playlist=False):
	"""Update the bouquets of all providers or only of one"""
	if e2m3u2bouquet.Status.is_running:
		print('[e2m3u2b] an update is already running', file=log)
		return
	providers_config = e2m3u2bouquet.Config()
	providers_config.read_config()
	providers = [x for x in providers_config.providers.values() if x.enabled and provider_name in (None, x.name) and not x.name.startswith('Supplier Name')]
	if not providers:
		e2m3u2bouquet.Status.message = _('There is no enabled provider.')
		return

	e2m3u2bouquet.Status.is_running = True
	e2m3u2bouquet.Status.debug = config.plugins.e2m3u2b.debug.value
	e2m3u2bouquet.Status.message = _('Starting...')
	e2m3u2bouquet.Status.warnings = []
	start_time = time.time()
	d = threads.deferToThread(process_providers, providers, providers_config, accept_short_playlist)
	d.addCallback(finish_update, providers, start_time, epgimport)
	d.addErrback(update_failed)


def run_update():
	"""Update without a screen, e.g. on schedule"""
	try:
		start_update()
	except Exception as e:
		update_error(e)


def update_error(e):
	e2m3u2bouquet.Status.is_running = False
	e2m3u2bouquet.Status.message = _('The update has failed: {}').format(type(e).__name__)
	print('[e2m3u2b] update error: {}: {}'.format(type(e).__name__, e), file=log)


def update_failed(failure):
	update_error(failure.value)


def process_providers(providers, providers_config, accept_short_playlist=False):
	"""Runs in a thread, return the names and times of the accounts that end soon"""
	providers_updated = False
	expiring = []
	for provider_config in providers:
		provider = e2m3u2bouquet.Provider(provider_config)
		provider.accept_short_playlist = accept_short_playlist
		try:
			providers_updated = provider.provider_update() or providers_updated
			provider.process_provider()
		except Exception as e:  # go on with the next provider
			e2m3u2bouquet.Status.warnings.append(_('{}: the update has failed ({})').format(provider_config.name, type(e).__name__))
			print('[e2m3u2b] {} failed: {}: {}'.format(provider_config.name, type(e).__name__, e), file=log)
			if config.plugins.e2m3u2b.debug.value:
				print(traceback.format_exc(), file=log)
		try:
			days = int(config.plugins.e2m3u2b.expirywarning.value)
			expires = provider.get_expiry_warning(days) if days else None
			if expires:
				expiring.append((provider_config.name, expires))
		except Exception as e:
			print('[e2m3u2b] unable to check the end of the account: ', type(e).__name__, file=log)

	try:
		e2m3u2bouquet.create_favourites_bouquet(config.plugins.e2m3u2b.favkeywords.value, config.plugins.e2m3u2b.favname.value)
	except Exception as e:
		print('[e2m3u2b] unable to create the bouquet of the keywords: {}: {}'.format(type(e).__name__, e), file=log)
	if providers_updated:
		providers_config.write_config()
	return expiring


def finish_update(expiring, providers, start_time, epgimport=None):
	"""Runs in the main thread: show the result, load the bouquets and start the EPG import"""
	e2m3u2bouquet.Status.is_running = False
	e2m3u2bouquet.Status.message = '\n'.join([_('The update has finished after {} seconds.').format(int(time.time() - start_time))] + e2m3u2bouquet.Status.warnings)
	print('[e2m3u2b] {}'.format(e2m3u2bouquet.Status.message), file=log)
	config.plugins.e2m3u2b.last_update.value = time.strftime('%d.%m.%Y %H:%M', time.localtime(time.time()))
	config.plugins.e2m3u2b.last_update.save()
	e2m3u2bouquet.reload_bouquets()

	if expiring:
		now = time.time()
		text = '\n'.join((_('The account of {} ends on {}') if expires > now else _('The account of {} has ended on {}')).format(name, time.strftime('%d.%m.%Y', time.localtime(expires)))
							for name, expires in expiring)
		AddPopup(text, MessageBox.TYPE_WARNING, 30, 'e2m3u2b_expiry')

	if EPGImport and config.plugins.e2m3u2b.do_epgimport.value:
		epgimport = epgimport or EPGImport.EPGImport(eEPGCache.getInstance(), lambda x: True)
		epgimport.sources = get_epg_sources(providers)
		epgimport.onDone = lambda *_args, **_kwargs: print('[e2m3u2b] EPG import finished', file=log)
		epgimport.beginImport(longDescUntil=time.time() + 5 * 24 * 3600)


def get_epg_sources(providers):
	"""Return the sources of the providers, the EPG-Importer starts with the last one"""
	sources = []
	for provider in providers:
		path = os.path.join(e2m3u2bouquet.EPGIMPORTPATH, 'suls_iptv_{}.sources.xml'.format(provider.get_file_name()))
		if os.path.isfile(path):  # not every playlist has an EPG
			try:
				sources.extend(EPGConfig.enumSourcesFile(path))
			except Exception as e:
				print('[e2m3u2b] unable to read the EPG sources: ', path, e, file=log)
	return sources[::-1]


def main(session, **kwargs):
	if EPGImport:
		session.open(E2m3u2b_Menu)
	else:
		session.openWithCallback(lambda *_args: session.open(E2m3u2b_Menu), MessageBox, _('EPG Import not found\nPlease install the EPG Import plugin'), MessageBox.TYPE_WARNING, timeout=10)


def done_configuring(*args):
	"""The schedule may have changed"""
	if autoStartTimer:
		autoStartTimer.update()


def autostart(reason, session=None, **kwargs):
	global autoStartTimer
	if reason == 0 and session and not autoStartTimer:
		autoStartTimer = AutoStartTimer()
		if config.plugins.e2m3u2b.autobouquetupdateatboot.value:
			run_update()


def quick_import(session, **kwargs):
	def confirmed(answer):
		if answer:
			run_update()

	session.openWithCallback(confirmed, MessageBox, _('Update of channels will start. This may take a few minutes.\nProceed?'), MessageBox.TYPE_YESNO, timeout=15, default=True)


def main_menu(menuid):
	return [(PLUGIN_NAME, quick_import, 'e2m3u2b', 45)] if menuid == 'mainmenu' else []


def has_archive(service):
	"""Show the entry in the menu of the channel list only for suitable channels"""
	return e2m3u2bouquet.get_stream_account(service.getPath()) is not None


def archive(session, **kwargs):
	from .archive import open_archive
	open_archive(session, **kwargs)


def get_optional_entries():
	"""Menu entries that can be switched on and off: setting and entries"""
	description = _('IPTV for Enigma2 - E2m3u2bouquet plugin')
	channel_menu = PluginDescriptor(name=_('IPTV TV archive'), description=_('TV archive of the selected IPTV channel'), where=PluginDescriptor.WHERE_CHANNEL_CONTEXT_MENU, fnc=archive)
	channel_menu.serviceFilter = has_archive
	return (
		(config.plugins.e2m3u2b.extensions, [PluginDescriptor(name=PLUGIN_NAME, description=description, where=PluginDescriptor.WHERE_EXTENSIONSMENU, fnc=quick_import)]),
		(config.plugins.e2m3u2b.mainmenu, [PluginDescriptor(name=PLUGIN_NAME, description=description, where=PluginDescriptor.WHERE_MENU, fnc=main_menu)]),
		(config.plugins.e2m3u2b.archive, [PluginDescriptor(name=_('IPTV TV archive'), description=_('TV archive of the current IPTV channel'), where=PluginDescriptor.WHERE_EXTENSIONSMENU, fnc=archive), channel_menu]),
	)


def update_menus(setting):
	for option, descriptors in optional_entries:
		if option is setting:
			for descriptor in descriptors:
				try:
					(plugins.addPlugin if setting.value else plugins.removePlugin)(descriptor)
				except (KeyError, ValueError) as e:  # it was not in the menu
					print('[e2m3u2b] unable to change the menu: ', e, file=log)


optional_entries = get_optional_entries()
for _option, _descriptors in optional_entries:
	_option.addNotifier(update_menus, initial_call=False)


def Plugins(**kwargs):
	result = [
		PluginDescriptor(name=PLUGIN_NAME, where=PluginDescriptor.WHERE_SESSIONSTART, fnc=autostart),
		PluginDescriptor(name=PLUGIN_NAME, description=_('IPTV for Enigma2 - E2m3u2bouquet plugin'), where=PluginDescriptor.WHERE_PLUGINMENU, icon='images/e2m3ubouquetlogo.png', fnc=main),
	]
	for option, descriptors in optional_entries:
		if option.value:
			result.extend(descriptors)
	return result
