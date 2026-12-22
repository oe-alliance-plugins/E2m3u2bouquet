"""Enter the address and login of a provider in the browser of a computer or phone. The server only runs while the
screen is open and needs the PIN that is shown on the TV.
"""
import hmac
from html import escape
import re
import secrets
import socket

from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.Label import Label
from Screens.Screen import Screen
from twisted.internet import reactor
from twisted.web import resource, server

from . import _, e2m3u2bouquet, log

PORT = 8093
MAX_PIN_ERRORS = 5

PAGE = '''<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>IPTV Bouquet Maker</title>
<style>body{{font-family:sans-serif;max-width:40em;margin:2em auto;padding:0 1em}}label{{display:block;margin-top:1em}}
input,select{{width:100%;box-sizing:border-box;padding:.5em;font-size:1em}}button{{margin-top:1.5em;padding:.6em 1.5em;font-size:1em}}.message{{font-weight:bold}}</style>
</head><body><h1>IPTV Bouquet Maker</h1>{}</body></html>'''


def get_address():
    """Address of the receiver in the home network, nothing is sent"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('192.0.2.1', 9))
            return s.getsockname()[0]
        except OSError:
            return socket.gethostname()


class InputPage(resource.Resource):
    isLeaf = True

    def __init__(self, providers_config, on_change):
        resource.Resource.__init__(self)
        self.config = providers_config
        self.on_change = on_change
        self.pin = '{:06d}'.format(secrets.randbelow(1000000))
        self.token = secrets.token_urlsafe(24)
        self.errors = 0

    def render_page(self, request, text, message=''):
        for name, value in (('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store'), ('Referrer-Policy', 'no-referrer'),
                            ('X-Frame-Options', 'DENY'), ('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")):
            request.setHeader(name, value)
        if message:
            text = '<p class="message">{}</p>{}'.format(escape(message), text)
        return PAGE.format(text).encode('utf-8')

    def get_pin_form(self):
        return '<form method="post"><label>{}<input name="pin" inputmode="numeric" autocomplete="off" autofocus></label><button>OK</button></form>'.format(escape(_('PIN shown on the TV')))

    def get_form(self):
        options = ['<option value="">{}</option>'.format(escape(_('New provider')))]
        options += ['<option>{}</option>'.format(escape(name)) for name in self.config.providers]
        fields = ''.join('<label>{}<input name="{}" type="{}" autocomplete="off"></label>'.format(escape(label), name, kind) for name, label, kind in (
            ('name', _('Name:'), 'text'), ('m3u', 'M3U url:', 'text'), ('epg', 'EPG url:', 'text'),
            ('username', _('Username:'), 'text'), ('password', _('Password:'), 'password')))
        return ('<form method="post"><input type="hidden" name="token" value="{}"><label>{}<select name="provider">{}</select></label>{}<p>{}</p><button>{}</button></form>'
                .format(self.token, escape(_('Provider')), ''.join(options), fields, escape(_('Empty fields of an existing provider are not changed.')), escape(_('Save'))))

    def render_GET(self, request):
        return self.render_page(request, self.get_pin_form())

    def render_POST(self, request):
        def get(name):
            return request.args.get(name.encode(), [b''])[0].decode('utf-8', 'replace').strip()

        if hmac.compare_digest(get('token').encode(), self.token.encode()):
            message = self.save(get)
            return self.render_page(request, self.get_form(), message)
        if self.errors >= MAX_PIN_ERRORS:
            request.setResponseCode(403)
            return self.render_page(request, '', _('Too many wrong PINs. Open the screen on the TV again.'))
        if hmac.compare_digest(get('pin').encode(), self.pin.encode()):
            return self.render_page(request, self.get_form())
        self.errors += 1
        request.setResponseCode(403)
        return self.render_page(request, self.get_pin_form(), _('Wrong PIN'))

    def save(self, get):
        """Change or add a provider, return the message for the page"""
        if e2m3u2bouquet.Status.is_running:
            return _('Update still in progress. Please wait.')
        values = dict((name, get(name)) for name in ('name', 'm3u', 'epg', 'username', 'password'))
        if any(re.search(r'[\x00-\x1f\x7f]|\]\]>', value) or len(value) > 2000 for value in values.values()):
            return _('Invalid characters.')
        if values['m3u'] and not re.match(r'(https?|file)://.|/.', values['m3u']) or values['epg'] and not re.match(r'(https?|file)://.', values['epg']):
            return _('Invalid address. It has to start with http:// or https://.')
        old_name = get('provider')
        name = values['name'] or old_name
        if not name:
            return _('Please enter a name.')
        file_names = [e2m3u2bouquet.get_safe_filename(x) for x in self.config.providers if x != old_name]
        if name in self.config.providers and name != old_name or e2m3u2bouquet.get_safe_filename(name, name) in file_names:
            return _('There is already a provider with this name.')
        provider = self.config.providers.get(old_name)
        if old_name and not provider:
            return _('This provider no longer exists.')
        if not provider:
            if not values['m3u']:
                return _('Please enter the address of the playlist.')
            provider = e2m3u2bouquet.ProviderConfig()
            provider.num = len(self.config.providers)
            provider.enabled = True
        old_file_name = e2m3u2bouquet.get_safe_filename(provider.name, 'provider{}'.format(provider.num))
        provider.name = name
        provider.m3u_url = values['m3u'] or provider.m3u_url
        provider.epg_url = values['epg'] or provider.epg_url
        provider.username = values['username'] or provider.username
        provider.password = values['password'] or provider.password
        if old_name and old_name != name:
            e2m3u2bouquet.rename_provider_files(old_file_name, e2m3u2bouquet.get_safe_filename(name, 'provider{}'.format(provider.num)))
            e2m3u2bouquet.reload_bouquets()
        # keep the order
        providers = [(x.name, x) for x in self.config.providers.values()]
        if not old_name:
            providers.append((name, provider))
        self.config.providers.clear()
        self.config.providers.update(providers)
        self.config.write_config()
        print('[e2m3u2b] provider saved with the browser', file=log)
        self.on_change(name)
        return _('{} has been saved.').format(name)


class E2m3u2b_WebInput(Screen):
    skin = """
    <screen position="center,center" size="600,300">
    <ePixmap pixmap="skin_default/buttons/red.png" position="0,0" size="140,40" transparent="1" alphatest="on" />
    <widget name="key_red" position="0,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="text" position="10,60" size="580,230" font="Regular;24" halign="center" valign="center" />
    </screen>"""

    def __init__(self, session, providers_config):
        Screen.__init__(self, session)
        self.setTitle(_('Enter a provider with the browser'))
        self['key_red'] = Button(_('Close'))
        self['text'] = Label()
        self['actions'] = ActionMap(['OkCancelActions', 'ColorActions'], {'cancel': self.close, 'red': self.close}, -2)
        self.page = InputPage(providers_config, self.saved)
        self.site = server.Site(self.page)
        self.site.displayTracebacks = False
        self.port = None
        for port in (PORT, 0):
            try:
                self.port = reactor.listenTCP(port, self.site)
                break
            except Exception as e:  # the port is in use
                print('[e2m3u2b] port {}: {}'.format(port, type(e).__name__), file=log)
        self.onClose.append(self.stop)
        self.update_text()

    def update_text(self, message=''):
        if self.port:
            text = _('Open this address in the browser of a computer or phone in your home network:\n\nhttp://{}:{}\n\nPIN: {}').format(get_address(), self.port.getHost().port, self.page.pin)
        else:
            text = _('Unable to start the web server.')
        self['text'].setText('{}\n\n{}'.format(text, message).strip())

    def saved(self, name):
        self.update_text(_('{} has been saved.').format(name))

    def stop(self):
        if self.port:
            self.port.stopListening()
            self.port = None
        self.page.token = secrets.token_urlsafe(24)  # connections that are still open
        self.page.errors = MAX_PIN_ERRORS
