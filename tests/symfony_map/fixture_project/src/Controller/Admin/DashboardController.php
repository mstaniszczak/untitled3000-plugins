<?php

namespace App\Controller\Admin;

use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\Routing\Annotation\Route;

class DashboardController
{
    // #[Route('/old')] is commented out: not a route
    #[Route('/admin', methods: 'GET')]
    public function indexAction(): Response
    {
        return new Response('admin');
    }
}
