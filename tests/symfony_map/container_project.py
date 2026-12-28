"""A small project whose container has what the source reading knows about: aliases, binds,
``resource`` folders with ``exclude``, attributes, a decorator, ``.env`` files. The same
files were compiled by a real Symfony 7 to check the expectations of ``test_container.py``."""

from __future__ import annotations

from pathlib import Path

SERVICES_YAML = """\
parameters:
    app.currency: 'PLN' # the shop's
    app.sender: "%env(MAIL_FROM)%"

services:
    _defaults:
        autowire: true
        autoconfigure: true
        bind:
            string $shopName: 'Shop'
            $currency: '%app.currency%'

    App\\:
        resource: '../src/'
        exclude:
            - '../src/{Dto,Entity}/'
            - '../src/Kernel.php'

    App\\Pay\\Gateway $backupGateway: '@App\\Pay\\PaypalGateway'

    App\\Pay\\PaypalGateway:
        arguments:
            $paypalKey: '%env(PAYPAL_KEY)%'

    app.mailer:
        class: App\\Service\\Mailer
        public: true
        arguments: ['%env(resolve:MAIL_DSN)%', '@App\\Pay\\PlainFormatter']
        tags: ['app.sender', { name: app.other, priority: 5 }]

    app.old_mailer:
        alias: app.mailer

when@test:
    services:
        App\\Pay\\Gateway: '@App\\Pay\\PaypalGateway'
"""

CHECKOUT = """\
<?php
namespace App\\Service;

use App\\Pay\\{Formatter, Gateway, Rates as Exchange};
use Psr\\Log\\LoggerInterface;
use Symfony\\Component\\DependencyInjection\\Attribute\\Autowire;
use Symfony\\Component\\DependencyInjection\\Attribute\\Target;
use Symfony\\Contracts\\Service\\Attribute\\Required;

/** It's the checkout: function __construct(Nope $nope) */
final class Checkout
{
    private Formatter $late;

    public function __construct(
        private readonly Gateway $gateway, // don't stop at this ' or )
        private Gateway $backupGateway,
        #[Target('backup_gateway')] private Gateway $other,
        private ?Formatter $formatter,
        private Exchange $rates,
        private LoggerInterface $logger,
        #[Autowire(service: 'app.old_mailer')] private object $mailer,
        #[Autowire('%kernel.project_dir%/var')] private string $dir,
        #[Autowire(param: 'app.currency')] private string $money,
        #[Autowire(env: 'APP_SECRET')] private string $secret,
        private string $shopName,
        private string $currency,
        private int $retries = 3,
    ) {
    }

    #[Required]
    public function setLate(Formatter $late): void
    {
        $this->late = $late;
        $this->gateway->pay(1);
    }
}
"""

FILES: dict[str, str] = {
    "config/services.yaml": SERVICES_YAML,
    ".env": (
        "# it's a comment\nAPP_SECRET=\nMAIL_FROM=shop@example.com # the sender\n"
        "PAYPAL_KEY=abc\nMAIL_DSN=\"smtp://user:hunter2@localhost\"\nexport GREETING='a\nb=c'\n"
        "MAIL_COPY=${MAIL_FROM}\n"
    ),
    ".env.local": "PAYPAL_KEY=live-key\nMAIL_FROM=me@example.com\n",
    "compose.yaml": "services:\n  mail:\n    environment:\n      FROM: ${MAIL_FROM:-x}\n",
    "src/Pay/Gateway.php": (
        "<?php\nnamespace App\\Pay;\n\ninterface Gateway\n{\n"
        "    public function pay(int $cents): void;\n}\n"
    ),
    "src/Pay/StripeGateway.php": (
        "<?php\nnamespace App\\Pay;\n\n"
        "use Symfony\\Component\\DependencyInjection\\Attribute\\AsAlias;\n\n"
        "#[AsAlias]\nclass StripeGateway implements Gateway\n{\n"
        "    public function pay(int $cents): void\n    {\n    }\n}\n"
    ),
    "src/Pay/PaypalGateway.php": (
        "<?php\nnamespace App\\Pay;\n\nclass PaypalGateway implements Gateway\n{\n"
        "    public function __construct(private string $paypalKey)\n    {\n    }\n\n"
        "    public function pay(int $cents): void\n    {\n    }\n}\n"
    ),
    "src/Pay/Formatter.php": "<?php\nnamespace App\\Pay;\n\ninterface Formatter\n{\n}\n",
    "src/Pay/PlainFormatter.php": (
        "<?php\nnamespace App\\Pay;\n\nabstract class Base implements Formatter\n{\n}\n"
    ).replace("abstract class Base", "class PlainFormatter"),
    "src/Pay/Rates.php": "<?php\nnamespace App\\Pay;\n\nclass Rates\n{\n}\n",
    "src/Pay/CachedRates.php": (
        "<?php\nnamespace App\\Pay;\n\n"
        "use Symfony\\Component\\DependencyInjection\\Attribute\\AsDecorator;\n"
        "use Symfony\\Component\\DependencyInjection\\Attribute\\AutowireDecorated;\n\n"
        "#[AsDecorator(decorates: Rates::class)]\nclass CachedRates extends Rates\n{\n"
        "    public function __construct(#[AutowireDecorated] private Rates $inner)\n"
        "    {\n    }\n}\n"
    ),
    "src/Dto/Order.php": (
        "<?php\nnamespace App\\Dto;\n\nuse App\\Pay\\Gateway;\n\nclass Order\n{\n"
        "    public function __construct(public Gateway $gateway)\n    {\n    }\n}\n"
    ),
    "src/Service/Mailer.php": (
        "<?php\nnamespace App\\Service;\n\nuse App\\Pay\\Formatter;\n"
        "use Symfony\\Component\\DependencyInjection\\Attribute\\Exclude;\n\n"
        "#[Exclude]\nclass Mailer\n{\n"
        "    public function __construct(private string $dsn, private Formatter $formatter)\n"
        "    {\n    }\n}\n"
    ),
    "src/Service/Checkout.php": CHECKOUT,
    "src/Controller/ShopController.php": (
        "<?php\nnamespace App\\Controller;\n\nuse App\\Service\\Checkout;\n"
        "use Symfony\\Component\\DependencyInjection\\ParameterBag\\ParameterBagInterface;\n"
        "use Symfony\\Component\\HttpFoundation\\Request;\n\nclass ShopController\n{\n"
        "    public function buy(Request $request, Checkout $checkout, int $id): void\n    {\n"
        "        $this->getParameter('app.currency');\n"
        "        $this->container->get('app.mailer');\n"
        "        $request->query->get('page');\n"
        "        $x = $_ENV['MAIL_FROM'];\n    }\n}\n"
    ),
}


def write(root: Path) -> Path:
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root
