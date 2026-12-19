# Contributing

Create a virtual environment with Python 3.11 or newer. From the checkout root:

~~~sh
python -m pip install .
python -W error -m unittest discover -s tests -v
python -m compileall -q src tests
~~~

To test a wheel instead, build and install into a fresh environment:

~~~sh
python -m pip wheel --no-deps --wheel-dir dist .
python -m pip install --no-index --force-reinstall dist/sheetstitch-1.0.0-py3-none-any.whl
python -W error -m unittest discover -s tests -v
~~~

Do not set PYTHONPATH when testing installed packages. Check both shell and library behavior. Demo status 1 is expected. Fixtures are synthetic; never attach actual customer exports, local paths or private reports to issues.

Keep matching independent of output rendering. When changing a decision, add a fixture to prove the previous failure, a counter-invariant test and a contract note. Keep runtime dependency-free and offline. Ensure diagnostics cannot accidentally expose cell data. Breaking changes to the JSON shape require a new schema identifier.
