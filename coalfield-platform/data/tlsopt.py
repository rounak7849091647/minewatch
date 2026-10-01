"""
How the command-line tools verify a server's certificate.

WHY THIS IS SHARED. Four tools reach a running deployment over HTTP:
check_api_live.py, contract.py, configure_gateway.py and check_gateway.py.
All four verify certificates by default, which is correct, and all four
therefore refused to talk to the stack the moment it had TLS — to a
Department's private CA exactly as to the development certificate. Four
inline copies of the fix is four things to keep in step, and this repository
has already paid for that once with grade bands (DECISIONS.md D5).

TWO OPTIONS, AND THEY ARE NOT EQUIVALENT.

  --ca-bundle PATH   verify against this PEM bundle. The production answer:
                     point it at the CA that issued the server's certificate
                     and verification still happens.
  --insecure         do not verify at all. For the self-signed certificate
                     from deploy/make-dev-cert.sh, and it says what it is.

Neither is the default. A tool that silently skipped verification would make
every one of these checks pass against an endpoint nobody authenticated.
"""


def add_arguments(parser):
    """Attach --ca-bundle and --insecure to an argparse parser."""
    parser.add_argument("--ca-bundle", metavar="PEM",
                        help="verify the server's certificate against this "
                             "bundle (the production answer for a private CA)")
    parser.add_argument("--insecure", action="store_true",
                        help="skip certificate verification entirely — for "
                             "the self-signed development certificate only")
    return parser


def context(args):
    """
    An ssl.SSLContext, or None to leave urllib's default alone.

    None rather than a default context on purpose: passing `context=` changes
    behaviour subtly even when the context is the default one, and the
    common case here is plain HTTP.
    """
    import ssl

    ca = getattr(args, "ca_bundle", None)
    if ca:
        return ssl.create_default_context(cafile=ca)
    if getattr(args, "insecure", False):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return None


def opener(ctx):
    """
    urlopen, with the context applied when there is one.

        open_url = tlsopt.opener(tlsopt.context(args))
        with open_url(request, timeout=30) as r: ...
    """
    import urllib.request

    def _open(req, timeout=60):
        if ctx is not None:
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        return urllib.request.urlopen(req, timeout=timeout)
    return _open
