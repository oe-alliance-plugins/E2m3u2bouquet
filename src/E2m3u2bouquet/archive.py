"""TV archive (catch-up) of Xtream Codes servers"""
import base64
from inspect import signature
import time
from urllib.parse import quote

from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.Label import Label
from Components.Sources.List import List
from enigma import eServiceReference
from Screens.InfoBar import MoviePlayer
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from twisted.internet import threads

from . import _, e2m3u2bouquet, log

END_MARGIN = 5  # minutes, programmes often end later


def decode_text(text):
    try:
        return base64.b64decode(text or '').decode('utf-8', 'replace').strip()
    except ValueError:
        return str(text).strip()


def load_programmes(account):
    """Return the recorded programmes of a channel, the latest first"""
    data = e2m3u2bouquet.Provider.xtream_request(account, 'get_simple_data_table', stream_id=account['stream_id'])
    listings = data.get('epg_listings') if isinstance(data, dict) else None
    if isinstance(listings, dict):  # some servers number the entries
        listings = listings.values()
    now = time.time()
    programmes = {}
    for entry in listings or []:
        if not isinstance(entry, dict) or not e2m3u2bouquet.to_int(entry.get('has_archive')):
            continue
        begin, end = (e2m3u2bouquet.to_int(entry.get(key)) for key in ('start_timestamp', 'stop_timestamp'))
        # the address needs the time zone of the server, it is the one of this text
        start = str(entry.get('start') or '')
        if not begin <= now or end <= begin or len(start) < 16:
            continue
        programmes[begin] = {'begin': begin, 'end': end, 'start': '{}:{}'.format(start[:10], start[11:16].replace(':', '-')),
                             'title': decode_text(entry.get('title')), 'description': decode_text(entry.get('description'))}
    return [programmes[begin] for begin in sorted(programmes, reverse=True)]


def get_archive_url(account, programme):
    return '{}/timeshift/{}/{}/{}/{}/{}.ts'.format(
        account['server'], quote(account['username'], safe=''), quote(account['password'], safe=''),
        (programme['end'] - programme['begin'] + 59) // 60 + END_MARGIN, programme['start'], account['stream_id'])


class E2m3u2b_ArchivePlayer(MoviePlayer):
    def __init__(self, session, service):
        # else the address with the login gets into the settings of the receiver
        options = {'fromMovieSelection': False} if 'fromMovieSelection' in signature(MoviePlayer.__init__).parameters else {}
        MoviePlayer.__init__(self, session, service, **options)
        self.skinName = ['E2m3u2b_ArchivePlayer', 'MoviePlayer']

    def leavePlayer(self):
        self.close()

    def leavePlayerOnExit(self):
        if self.shown:
            self.hide()
        else:
            self.close()

    def doEofInternal(self, playing):
        if self.execing:
            self.close()

    def showMovies(self):
        pass

    def movieSelected(self, service):
        pass


class E2m3u2b_Archive(Screen):
    skin = """
    <screen position="center,center" size="800,560">
    <ePixmap pixmap="skin_default/buttons/red.png" position="0,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/green.png" position="140,0" size="140,40" transparent="1" alphatest="on" />
    <widget name="key_red" position="0,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_green" position="140,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget source="list" render="Listbox" position="10,50" size="780,390" scrollbarMode="showOnDemand">
        <convert type="TemplatedMultiContent">
            {"template": [
                MultiContentEntryText(pos = (10, 0), size = (230, 30), font=0, flags = RT_HALIGN_LEFT|RT_VALIGN_CENTER, text = 0),
                MultiContentEntryText(pos = (245, 0), size = (520, 30), font=0, flags = RT_HALIGN_LEFT|RT_VALIGN_CENTER, text = 1),
                ],
                "fonts": [gFont("Regular",22)],
                "itemHeight": 30
            }
        </convert>
    </widget>
    <widget name="status" position="10,450" size="780,100" font="Regular;18" />
    </screen>"""

    def __init__(self, session, account, name, service_type):
        Screen.__init__(self, session)
        self.setTitle(_('TV archive - {}').format(name))
        self.account = account
        self.service_type = service_type
        self.programmes = []
        self.closed = False
        self['list'] = List([])
        self['list'].onSelectionChanged.append(self.show_description)
        self['status'] = Label(_('Please wait...'))
        self['key_red'] = Button(_('Close'))
        self['key_green'] = Button(_('Play'))
        self['actions'] = ActionMap(['OkCancelActions', 'ColorActions'],
                                    {
                                        'ok': self.key_play,
                                        'green': self.key_play,
                                        'cancel': self.close,
                                        'red': self.close,
                                    }, -2)
        self.onClose.append(self.on_close)
        self.onFirstExecBegin.append(self.load)

    def on_close(self):
        self.closed = True

    def load(self):
        d = threads.deferToThread(load_programmes, self.account)
        d.addCallbacks(self.loaded, self.load_failed)

    def load_failed(self, failure):
        print('[e2m3u2b] TV archive error: ', failure.type.__name__, file=log)  # the message contains the login
        if not self.closed:
            self['status'].setText(_('Unable to read the TV archive from the server.'))

    def loaded(self, programmes):
        if self.closed:
            return
        self.programmes = programmes
        self['list'].setList([(time.strftime('%d.%m. %H:%M', time.localtime(x['begin'])) + time.strftime(' - %H:%M', time.localtime(x['end'])), x['title']) for x in programmes])
        if programmes:
            self.show_description()
        else:
            self['status'].setText(_('There is no TV archive for this channel.'))

    def show_description(self):
        if self.programmes:
            self['status'].setText(self.programmes[self['list'].getIndex() or 0]['description'])

    def key_play(self):
        if self.programmes:
            programme = self.programmes[self['list'].getIndex() or 0]
            service = eServiceReference(self.service_type, 0, get_archive_url(self.account, programme))
            service.setName(programme['title'])
            self.session.open(E2m3u2b_ArchivePlayer, service)


def open_archive(session, service=None, serviceref=None, **kwargs):
    """Entry of the extensions menu (current channel) and of the menu of the channel list"""
    service = service or serviceref or session.nav.getCurrentlyPlayingServiceReference()
    account = e2m3u2bouquet.get_stream_account(service.getPath()) if service else None
    if not account:
        session.open(MessageBox, _('The TV archive is only available for live channels of Xtream Codes servers.'), MessageBox.TYPE_INFO, timeout=10)
        return
    name = service.getName() or service.toString().rpartition(':')[2]
    session.open(E2m3u2b_Archive, account, name, service.type if service.type in (4097, 5001, 5002) else 4097)
