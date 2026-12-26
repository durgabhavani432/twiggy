from typing import Literal
from pydantic import BaseModel, Field
from mcp.server.fastmcp import FastMCP, Context
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from . import core, genie

class Item(BaseModel): dish_id: str; name: str; quantity: int; price: int
class Cart(BaseModel): items: list[Item]; total: int; restaurant: str | None; eta_minutes: int | None
class Preview(Cart): confirmation_id: str | None; over_default_budget: bool; message: str
class Order(Cart): order_id: str; status: str
class Dish(BaseModel): id: str; name: str; veg_type: str; spice_level: int; allergens: list[str]; price: int; rating: float; eta_minutes: int
class Restaurant(BaseModel): id: str; name: str; cuisine: str; rating: float; dishes: list[Dish]

mcp = FastMCP("twiggy", stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

def me(ctx: Context):
    return core.user(ctx.request_context.request.headers["authorization"][7:])

@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "", max_price: int | None = None,
                       min_rating: float = 0, max_eta: int | None = None, min_spice: int = 1) -> list[Restaurant]:
    """Search open restaurants. query matches dish names. Results already respect diet and allergies."""
    return core.search(me(ctx), query, cuisine, max_price, min_rating, max_eta, min_spice)

@mcp.tool()
def get_menu(restaurant_id: str, ctx: Context) -> list[Dish]:
    """Menu, limited to dishes safe for this user."""
    p = me(ctx)["p"]; r = core.deliverable(p, restaurant_id)
    return [core.dish_view(p, r, d) for d in core.MENU[restaurant_id] if not core.unsafe(p, d)]

@mcp.tool()
def add_to_cart(dish_id: str, ctx: Context, quantity: int = 1) -> Cart:
    """Add quantity of a dish. A negative quantity removes."""
    u = me(ctx); core.add(u, dish_id, quantity); return core.cart(u)

@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the cart."""
    return core.cart(me(ctx))

@mcp.tool()
def preview_order(ctx: Context, max_total: int | None = None, high_value_ok: bool = False) -> Preview:
    """Preview and get a confirmation id. Set max_total if the user gave a limit. high_value_ok only after the user re-confirms."""
    return core.preview(me(ctx), max_total, high_value_ok)

@mcp.tool()
def place_order(confirmation_id: str, ctx: Context) -> Order:
    """Place the order. Call only after the user says yes to the preview."""
    return core.place(me(ctx), confirmation_id)

@mcp.tool()
def track_order(order_id: str, ctx: Context) -> Order:
    """Order status."""
    return core.track(me(ctx), order_id)

@mcp.tool()
def cancel_order(order_id: str, ctx: Context) -> Order:
    """Cancel before preparation starts."""
    return core.cancel(me(ctx), order_id)

class Profile(BaseModel):
    diet: Literal["veg","jain","eggetarian","nonveg"]
    allergens: list[str] = []
    city: str
    budget: int = Field(500, gt=0)
    address: str = ""
    lat: float | None = None
    lng: float | None = None
class Signup(Profile): email: str; password: str = Field(min_length=8)
class Login(BaseModel): email: str; password: str

def clean(b, *drop):
    p = b.model_dump(exclude=set(drop))
    p["allergens"] = [a.strip().lower().replace(" ", "_") for a in p["allergens"]]
    return p

def route(path, model, fn):
    @mcp.custom_route(path, methods=["POST"])
    async def handler(req: Request):
        try: return JSONResponse({"token": fn(model.model_validate(await req.json()))})
        except ValueError as e: return JSONResponse({"error": str(e)}, 400)

route("/api/eval/token", Profile, lambda b: core.create_user(clean(b)))
route("/api/signup", Signup, lambda b: core.create_user(clean(b, "email", "password"), b.email.lower(), b.password))
route("/api/login", Login, lambda b: core.login(b.email.lower(), b.password))

genie.register(mcp)
inner = mcp.streamable_http_app()

async def app(scope, receive, send):
    if scope["type"] == "http" and scope["path"].startswith("/mcp"):
        auth = dict(scope["headers"]).get(b"authorization", b"").decode()
        if not (auth.startswith("Bearer ") and core.user(auth[7:])):
            return await JSONResponse({"error": "unauthorized"}, 401)(scope, receive, send)
    await inner(scope, receive, send)
