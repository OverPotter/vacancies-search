from setuptools import find_packages, setup


setup(
    name="vacancies-search",
    version="0.2.0",
    description="Local deterministic IT vacancy search across public sources",
    packages=find_packages(),
    python_requires=">=3.9",
    extras_require={
        "web": ["fastapi>=0.115,<1", "uvicorn>=0.30,<1"],
        "test": ["httpx>=0.27,<1"],
        "browser": ["playwright>=1.50,<2"],
        "telegram": ["Telethon>=1.42,<2"],
    },
    entry_points={"console_scripts": ["vacancies-search=vacancies_search.presentation.cli:main"]},
)
