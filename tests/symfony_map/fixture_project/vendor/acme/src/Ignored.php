<?php
namespace App\Controller;
use Symfony\Component\Routing\Attribute\Route;
class Ignored { #[Route('/vendor', name: 'vendor_route')] public function x() {} }
