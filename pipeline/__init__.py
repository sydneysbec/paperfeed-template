import warnings

# macOS system Python links LibreSSL; urllib3 2.x warns about it on every run, harmlessly.
warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL")
