"""Use the fixed container egress proxy only inside isolated workspaces.

The network namespace and external Squid ACL enforce the boundary; this helper
preserves functionality for clients that deliberately ignore host proxies.
"""
import os


def workspace_proxy_enabled():
    return os.environ.get('TIERACT_WORKSPACE') == '1'
