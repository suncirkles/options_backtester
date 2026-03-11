from kiteconnect import KiteConnect
from dotenv import load_dotenv
import os

from pprint import pprint
import logging


load_dotenv()

# https://kite.trade/connect/login?v=3&api_key=your_api_key


api_key = os.getenv("KITE_API_KEY")
api_secret = os.getenv("KITE_API_SECRET")
request_token = os.getenv("KITE_REQUEST_TOKEN")


def manualLogin():
    global access_token, kite

    print(" Visit URL , Enter Details and get RequestToken :")
    login_url = "https://kite.trade/connect/login?api_key=" + api_key
    print(login_url)

    code = input("Enter RedirectURI token ")

    data = kite.generate_session(code, api_secret=secret_key)
    kite.set_access_token(data["access_token"])

    accessToken = data["access_token"]
    print("Access Token = ", accessToken)
    access_token = accessToken
    kite.set_access_token(access_token)

    with open("zerodha_api_key.txt", 'w') as file:
        file.write(api_key)
    with open("zerodha_access_token.txt", 'w') as file:
        file.write(accessToken)


manualLogin()

print(f"Access Token: {data['access_token']}")

