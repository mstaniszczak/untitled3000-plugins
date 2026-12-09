<?php

namespace App\Controller;

use App\Entity\Post;
use Symfony\Bundle\FrameworkBundle\Controller\AbstractController;
use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\Routing\Attribute\Route;

#[Route('/blog', name: 'blog_')]
class BlogController extends AbstractController
{
    #[Route('', name: 'index', methods: ['GET'])]
    public function index(): Response
    {
        return $this->render('blog/index.html.twig');
    }

    #[Route(
        path: '/{slug}',
        name: 'show',
        requirements: ['slug' => '[a-z0-9\-]+'],
        methods: ['GET', 'HEAD'],
    )]
    public function show(Post $post): Response
    {
        if ($post->isDraft()) {
            return $this->redirectToRoute('blog_index');
        }

        return $this->render('blog/show.html.twig', ['post' => $post]);
    }

    #[Route('/{id}/edit')]
    public function edit(Post $post): Response
    {
        return $this->render('blog/show.html.twig', ['post' => $post, 'edit' => true]);
    }

    public function feed(): Response
    {
        return new Response('<rss/>');
    }
}
