from setuptools import setup, find_packages
import os

with open("README.md", "r", encoding="utf-8") as f:
    long_description = f.read()

# Single source of truth for the version: pylint_pro/__init__.py
version = "2.0.0"
with open(os.path.join("pylint_pro", "__init__.py"), encoding="utf-8") as f:
    for line in f:
        if line.startswith("__version__"):
            version = line.split("=")[1].strip().strip('"').strip("'")
            break

setup(
    name="pylint-pro",
    version=version,
    author="Pandey SAN",
    author_email="sanchitpandey@users.noreply.github.com",
    description="Static code analyzer with cross-file analysis and caching",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/pandeySAN/PyCodeR",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Topic :: Software Development :: Quality Assurance",
        "Topic :: Software Development :: Testing",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "License :: OSI Approved :: MIT License",
    ],
    python_requires=">=3.8",
    install_requires=[
        # No runtime dependencies - stdlib only!
    ],
    extras_require={
        'dev': [
            'pytest>=7.0.0',
            'coverage>=6.0',
            'pre-commit>=2.20.0',
        ]
    },
    entry_points={
        "console_scripts": [
            "pylint-pro=pylint_pro.cli:main",
        ],
    },
)
