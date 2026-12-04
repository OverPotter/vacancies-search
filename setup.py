from setuptools import find_packages, setup


setup(
    name="vacancies-search",
    version="0.2.0",
    description="Local deterministic IT vacancy search across public sources",
    packages=find_packages(),
    python_requires=">=3.9",
    entry_points={"console_scripts": ["vacancies-search=vacancies_search.presentation.cli:main"]},
)
