"""The memory console: a local web page that shows the tools using memory and the memories.

- ``auth``: one-time codes and cookie sessions (`ConsoleAuth`);
- ``clients``: which tools use the service and their recent requests (`ClientTracker`);
- ``app``: the routes ``/console*`` and ``/agent/console/code`` (`ConsoleApp`), which the
  gateway hands these paths to, and the page's files in ``static/``.

``app`` imports the gateway, which imports ``clients``; import ``ConsoleApp`` from
``quotemem.agent.console.app``.
"""
