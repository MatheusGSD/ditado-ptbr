"""Entry point para o PyInstaller.

O empacotador trata o script de entrada como ``__main__``, então não podemos
usar imports relativos aqui. Importamos o pacote instalado e chamamos main().
"""

from wisprflow.app import main

if __name__ == "__main__":
    main()
